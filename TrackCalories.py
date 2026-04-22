import re
import tkinter as tk
from tkinter import messagebox
import customtkinter as ctk
import threading
import requests
import json
import sys
from faster_whisper import WhisperModel
import sounddevice as sd
import numpy as np
import scipy.io.wavfile as wav
from Logger import FoodLogger
from Options import AppOptions

# --- CONFIGURATION ---
OLLAMA_MODEL = "llama3"
WHISPER_MODEL_SIZE = "base" # "tiny" for speed, "base" for balance

class CalorieTrackerApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Open Source Calorie Tracker (Local AI)")
        self.geometry("960x1200")
        self.minsize(720, 560)
        self.configure(fg_color=("gray97", "gray10"))
        
        self.recording = False
        self.audio_data = []
        self.fs = 16000 # Whisper prefers 16kHz

        self.current_meal_data = None
        self.current_ingredients = []  # Fixes the AttributeError
        self.conversation_history = [] 
        self.db = FoodLogger()         
        self.options = AppOptions()

        self._goal_sync_lock = False
        self.goal_calories_var = tk.DoubleVar(value=float(self.options.daily_calorie_goal))
        self.macro_carbs_var = tk.DoubleVar(value=float(self.options.macro_split.get("carbs", 40.0)))
        self.macro_fat_var = tk.DoubleVar(value=float(self.options.macro_split.get("fat", 30.0)))
        self.macro_protein_var = tk.DoubleVar(value=float(self.options.macro_split.get("protein", 30.0)))
        
        self.whisper = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
        self.setup_ui()

    def _sync_history_aspect(self, event=None):
        """History scroll area uses width:height 1:1.5 (tall rectangle)."""
        try:
            w = self._history_viewport.winfo_width()
            if w < 8:
                w = max(self._history_area.winfo_width() - 4, 0)
            if w < 8:
                return
            h = max(int(w * 1.5), 120)
            self._history_viewport.configure(height=h)
        except tk.TclError:
            pass

    def _round1(self, v):
        return round(float(v), 1)

    def _clamp(self, v, lo, hi):
        return max(lo, min(hi, v))

    def _today_saved_totals(self):
        from datetime import datetime

        today = datetime.now().strftime("%Y-%m-%d")
        totals = {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0}
        for entry in self.db.load_all():
            ts = str(entry.get("timestamp", ""))
            if not ts.startswith(today):
                continue
            macros = entry.get("total_macros") or {}
            for key in ("calories", "protein", "carbs", "fat"):
                try:
                    totals[key] += float(macros.get(key, 0) or 0)
                except (TypeError, ValueError):
                    pass
        return totals

    def _progress_color(self, today_total, goal):
        if goal <= 0:
            return "#c62828"
        ratio = today_total / goal
        if ratio > 1.0:
            return "#000000"
        if ratio >= 0.8:
            return "#c62828"
        if ratio >= 0.5:
            return "#ffb300"
        return "#2e7d32"

    def _update_goal_progress_ui(self):
        goal = float(self.goal_calories_var.get() or 0)
        # Day totals only include meals already saved to the log (not current preview).
        totals = self._today_saved_totals()
        today_total = totals["calories"]

        color = self._progress_color(today_total, goal)
        self._preview_calorie_value.configure(text_color=color)

        if hasattr(self, "_today_progress_value"):
            cal_pct = (today_total / goal * 100.0) if goal > 0 else 0.0
            self._today_progress_value.configure(
                text=f"Calories {today_total:.1f} / {goal:.1f} kcal ({cal_pct:.1f}%)",
                text_color=color,
            )

        carb_goal_g = (goal * (float(self.macro_carbs_var.get() or 0) / 100.0) / 4.0) if goal > 0 else 0.0
        fat_goal_g = (goal * (float(self.macro_fat_var.get() or 0) / 100.0) / 9.0) if goal > 0 else 0.0
        protein_goal_g = (goal * (float(self.macro_protein_var.get() or 0) / 100.0) / 4.0) if goal > 0 else 0.0

        if hasattr(self, "_protein_progress_value"):
            p_pct = (totals["protein"] / protein_goal_g * 100.0) if protein_goal_g > 0 else 0.0
            c_pct = (totals["carbs"] / carb_goal_g * 100.0) if carb_goal_g > 0 else 0.0
            f_pct = (totals["fat"] / fat_goal_g * 100.0) if fat_goal_g > 0 else 0.0
            self._protein_progress_value.configure(
                text=f"Protein {totals['protein']:.1f}g / {protein_goal_g:.1f}g ({p_pct:.1f}%)",
                text_color="#1976d2",
            )
            self._carbs_progress_value.configure(
                text=f"Carbs {totals['carbs']:.1f}g / {carb_goal_g:.1f}g ({c_pct:.1f}%)",
                text_color="#ef6c00",
            )
            self._fat_progress_value.configure(
                text=f"Fat {totals['fat']:.1f}g / {fat_goal_g:.1f}g ({f_pct:.1f}%)",
                text_color="#8e24aa",
            )

        # Update any meal cards' calorie colors to match day progress
        for lbl in getattr(self, "_history_calorie_labels", []):
            try:
                lbl.configure(text_color=color)
            except tk.TclError:
                pass

    def _set_macro_split(self, changed_key, new_value):
        """Set one macro percent; split remaining equally between other two."""
        if self._goal_sync_lock:
            return
        self._goal_sync_lock = True
        try:
            v = self._clamp(self._round1(new_value), 0.0, 100.0)
            rem = self._round1(100.0 - v)

            other = [k for k in ("carbs", "fat", "protein") if k != changed_key]
            o1 = self._round1(rem / 2.0)
            o2 = self._round1(100.0 - v - o1)  # ensures total is exactly 100.0

            if changed_key == "carbs":
                self.macro_carbs_var.set(v)
                self.macro_fat_var.set(o1)
                self.macro_protein_var.set(o2)
            elif changed_key == "fat":
                self.macro_fat_var.set(v)
                self.macro_carbs_var.set(o1)
                self.macro_protein_var.set(o2)
            else:
                self.macro_protein_var.set(v)
                self.macro_carbs_var.set(o1)
                self.macro_fat_var.set(o2)

            if hasattr(self, "_macro_carbs_entry"):
                self._macro_carbs_entry.delete(0, "end")
                self._macro_carbs_entry.insert(0, f"{self.macro_carbs_var.get():.1f}")
                self._macro_fat_entry.delete(0, "end")
                self._macro_fat_entry.insert(0, f"{self.macro_fat_var.get():.1f}")
                self._macro_protein_entry.delete(0, "end")
                self._macro_protein_entry.insert(0, f"{self.macro_protein_var.get():.1f}")
            if hasattr(self, "_macro_carbs_slider"):
                self._macro_carbs_slider.set(float(self.macro_carbs_var.get()))
                self._macro_fat_slider.set(float(self.macro_fat_var.get()))
                self._macro_protein_slider.set(float(self.macro_protein_var.get()))

            self.options.macro_split = {
                "carbs": float(self.macro_carbs_var.get()),
                "fat": float(self.macro_fat_var.get()),
                "protein": float(self.macro_protein_var.get()),
            }
            self.options.save()
            self._update_goal_progress_ui()
        finally:
            self._goal_sync_lock = False

    def compute_totals_from_ingredients(self, ingredients_list):
        """Sum calories/macros from USDA data for each ingredient row (source of truth)."""
        total_data = {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0}
        if not isinstance(ingredients_list, list):
            return total_data
        for entry in ingredients_list:
            name = entry.get("item", "unknown food")
            try:
                weight = float(entry.get("weight_g", 0) or 0)
            except (TypeError, ValueError):
                weight = 0.0
            raw_nutrients = self.get_usda_data(name)
            scaler = weight / 100.0
            total_data["calories"] += round(raw_nutrients.get("kcal", 0) * scaler, 2)
            total_data["protein"] += round(raw_nutrients.get("pro", 0) * scaler, 2)
            total_data["carbs"] += round(raw_nutrients.get("cho", 0) * scaler, 2)
            total_data["fat"] += round(raw_nutrients.get("fat", 0) * scaler, 2)
        return total_data

    def _apply_preview_totals(self, data):
        """Update only the calorie/macro header from computed totals."""
        cals = data.get("calories", 0)
        self._preview_calorie_value.configure(text=str(int(round(cals))))
        p, c_, f = data.get("protein", 0), data.get("carbs", 0), data.get("fat", 0)
        self._preview_macro_row.configure(
            text=f"Protein {p:.1f} g   ·   Carbs {c_:.1f} g   ·   Fat {f:.1f} g"
        )

    def _recalculate_meal_from_ingredients(self):
        """Recompute current_meal_data from self.current_ingredients and refresh header."""
        self.current_meal_data = self.compute_totals_from_ingredients(self.current_ingredients)
        self._apply_preview_totals(self.current_meal_data)
        self._update_goal_progress_ui()

    def _clear_ingredient_rows(self):
        for w in self._preview_ingredients_frame.winfo_children():
            w.destroy()

    def _add_ingredient_row_editable(self, index):
        ing = self.current_ingredients[index] if index < len(self.current_ingredients) else {}
        row = ctk.CTkFrame(self._preview_ingredients_frame, fg_color="transparent")
        row.pack(fill="x", pady=2)

        name_entry = ctk.CTkEntry(row, width=200, font=("Arial", 13))
        name_entry.insert(0, str(ing.get("item", "")))
        name_entry.pack(side="left", padx=(0, 8))

        ctk.CTkLabel(row, text="g", font=("Arial", 12)).pack(side="left")
        weight_entry = ctk.CTkEntry(row, width=64, justify="right", font=("Arial", 13))
        try:
            wg = ing.get("weight_g", 0)
            weight_entry.insert(0, f"{float(wg):.1f}")
        except (TypeError, ValueError):
            weight_entry.insert(0, "0.0")
        weight_entry.pack(side="left", padx=(4, 8))

        corr = ing.get("correction")
        if corr and str(corr).lower() != "none":
            ctk.CTkLabel(
                row,
                text=f"({corr})",
                font=("Arial", 11),
                text_color="gray60",
                anchor="e",
            ).pack(side="left", fill="x", expand=True)

        def commit(event=None):
            item = name_entry.get().strip() or "unknown food"
            try:
                wg = float(weight_entry.get().strip().replace(",", "."))
            except ValueError:
                wg = float(self.current_ingredients[index].get("weight_g", 0) or 0)
                weight_entry.delete(0, "end")
                weight_entry.insert(0, f"{wg:.1f}")
            self.current_ingredients[index]["item"] = item
            self.current_ingredients[index]["weight_g"] = round(wg, 1)
            self._recalculate_meal_from_ingredients()

        name_entry.bind("<FocusOut>", commit)
        name_entry.bind("<Return>", commit)
        weight_entry.bind("<FocusOut>", commit)
        weight_entry.bind("<Return>", commit)

        def remove_row():
            if 0 <= index < len(self.current_ingredients):
                self.current_ingredients.pop(index)
                self._rebuild_editable_ingredient_rows()
                self._recalculate_meal_from_ingredients()

        ctk.CTkButton(
            row,
            text="✕",
            width=28,
            height=24,
            fg_color=("gray75", "gray35"),
            hover_color=("gray65", "gray45"),
            font=("Arial", 12),
            command=remove_row,
        ).pack(side="right")

    def _rebuild_editable_ingredient_rows(self):
        self._clear_ingredient_rows()
        if not self.current_ingredients:
            ctk.CTkLabel(
                self._preview_ingredients_frame,
                text="No ingredients yet. Record again or add items.",
                font=("Arial", 12),
                text_color="gray60",
            ).pack(anchor="w", pady=4)
            return
        for i in range(len(self.current_ingredients)):
            self._add_ingredient_row_editable(i)

    def _meal_card(self, parent, data, ingredients, timestamp=None):
        """One rounded card: same info hierarchy as preview (compact)."""
        card = ctk.CTkFrame(parent, corner_radius=12, fg_color=("gray90", "gray17"))
        card.pack(fill="x", pady=8, padx=4)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=12, pady=10)

        if timestamp:
            ctk.CTkLabel(
                inner,
                text=timestamp,
                font=("Arial", 11),
                text_color="gray60",
                anchor="w",
            ).pack(fill="x")

        macros = data
        cal_val = int(round(macros.get("calories", 0))) if macros else 0
        cal_header = ctk.CTkFrame(inner, fg_color="transparent")
        cal_header.pack(fill="x", pady=(4, 0))
        cal_lbl = ctk.CTkLabel(
            cal_header,
            text=str(cal_val),
            font=("Arial", 32, "bold"),
            text_color="#c62828",
        )
        cal_lbl.pack()
        if not hasattr(self, "_history_calorie_labels"):
            self._history_calorie_labels = []
        self._history_calorie_labels.append(cal_lbl)
        ctk.CTkLabel(
            cal_header,
            text="Calories",
            font=("Arial", 13),
            text_color=("gray30", "gray75"),
        ).pack()

        p, c_, f = (
            macros.get("protein", 0),
            macros.get("carbs", 0),
            macros.get("fat", 0),
        )
        macro_row = ctk.CTkFrame(inner, fg_color="transparent")
        macro_row.pack(fill="x", pady=(8, 6))
        ctk.CTkLabel(
            macro_row,
            text=f"Protein {p:.1f} g   ·   Carbs {c_:.1f} g   ·   Fat {f:.1f} g",
            font=("Arial", 12),
            anchor="center",
        ).pack()

        for ing in ingredients or []:
            item = ing.get("item", "?")
            wgt = ing.get("weight_g", 0)
            corr = ing.get("correction")
            line_fr = ctk.CTkFrame(inner, fg_color="transparent")
            line_fr.pack(fill="x", pady=1)
            ctk.CTkLabel(
                line_fr,
                text=f"• {item}  ·  {wgt} g",
                font=("Arial", 12),
                anchor="w",
            ).pack(side="left", fill="x", expand=True)
            if corr and str(corr).lower() != "none":
                ctk.CTkLabel(
                    line_fr,
                    text=str(corr),
                    font=("Arial", 10),
                    text_color="gray60",
                    anchor="e",
                ).pack(side="right")

        return card

    def refresh_history_panel(self):
        self._history_calorie_labels = []
        for w in self._history_scroll.winfo_children():
            w.destroy()
        entries = list(reversed(self.db.load_all()))
        if not entries:
            ctk.CTkLabel(
                self._history_scroll,
                text="No meals logged yet.",
                text_color="gray60",
                font=("Arial", 13),
            ).pack(pady=20)
            self._update_goal_progress_ui()
            return
        for entry in entries:
            ts = entry.get("timestamp")
            macros = entry.get("total_macros") or {}
            ings = entry.get("ingredients") or []
            self._meal_card(self._history_scroll, macros, ings, timestamp=ts)
        self._update_goal_progress_ui()

    def setup_ui(self):
        self.grid_columnconfigure(0, weight=2, uniform="main")
        self.grid_columnconfigure(1, weight=3, uniform="main")
        self.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(16, 8), pady=16)

        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 16), pady=16)

        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(left, text="Conversation & preview", font=("Arial", 20, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )

        preview_shell = ctk.CTkFrame(left, corner_radius=14, fg_color=("gray92", "gray20"))
        preview_shell.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        preview_shell.grid_rowconfigure(2, weight=1)
        preview_shell.grid_columnconfigure(0, weight=1)

        cal_block = ctk.CTkFrame(preview_shell, fg_color="transparent")
        cal_block.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 4))

        self._preview_calorie_value = ctk.CTkLabel(
            cal_block,
            text="—",
            font=("Arial", 44, "bold"),
            text_color="#c62828",
        )
        self._preview_calorie_value.pack()
        self._preview_calorie_label = ctk.CTkLabel(
            cal_block,
            text="Calories",
            font=("Arial", 14),
            text_color=("gray25", "gray80"),
        )
        self._preview_calorie_label.pack()

        self._preview_macro_row = ctk.CTkLabel(
            preview_shell,
            text="Protein — g   ·   Carbs — g   ·   Fat — g",
            font=("Arial", 13),
            text_color=("gray35", "gray70"),
        )
        self._preview_macro_row.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))

        ing_container = ctk.CTkFrame(preview_shell, fg_color="transparent")
        ing_container.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        ing_container.grid_rowconfigure(1, weight=1)
        ing_container.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            ing_container,
            text="Ingredients (estimated)",
            font=("Arial", 12, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="nw")

        self._preview_ingredients_frame = ctk.CTkScrollableFrame(
            ing_container,
            fg_color=("gray95", "gray22"),
            corner_radius=10,
            height=200,
        )
        self._preview_ingredients_frame.grid(row=1, column=0, sticky="nsew", pady=(6, 0))

        ctk.CTkLabel(
            self._preview_ingredients_frame,
            text="Log a meal to see ingredients.",
            font=("Arial", 12),
            text_color="gray60",
        ).pack(anchor="w", pady=4)

        bottom_left = ctk.CTkFrame(left, fg_color="transparent")
        bottom_left.grid(row=2, column=0, sticky="ew")

        self.status_label = ctk.CTkLabel(
            bottom_left, text="Ready to record...", text_color="gray"
        )
        self.status_label.pack(pady=(0, 8))

        self.button_frame = ctk.CTkFrame(bottom_left, fg_color="transparent")
        self.button_frame.pack(pady=4)

        self.record_btn = ctk.CTkButton(
            self.button_frame,
            text="● Record Meal",
            fg_color="#d32f2f",
            hover_color="#b71c1c",
            command=self.toggle_record,
        )
        self.record_btn.grid(row=0, column=0, padx=10)

        self.save_btn = ctk.CTkButton(
            self.button_frame,
            text="✓ Save Meal",
            fg_color="#388e3c",
            state="disabled",
            command=self.save_meal,
        )
        self.save_btn.grid(row=0, column=1, padx=10)

        # Goal / targets pane (above history)
        goal_panel = ctk.CTkFrame(right, corner_radius=14, fg_color=("gray92", "gray20"))
        goal_panel.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(goal_panel, text="Daily goal", font=("Arial", 16, "bold")).pack(
            anchor="w", padx=14, pady=(12, 0)
        )

        progress_row = ctk.CTkFrame(goal_panel, fg_color="transparent")
        progress_row.pack(fill="x", padx=14, pady=(6, 10))
        progress_row.grid_columnconfigure(0, weight=1)
        progress_row.grid_columnconfigure(1, weight=1)

        self._today_progress_value = ctk.CTkLabel(
            progress_row,
            text=f"Calories 0.0 / {float(self.goal_calories_var.get() or 0):.1f} kcal (0.0%)",
            font=("Arial", 13, "bold"),
            text_color="#2e7d32",
            anchor="w",
            justify="left",
        )
        self._today_progress_value.grid(row=0, column=0, sticky="nw", padx=(0, 12))

        macro_progress = ctk.CTkFrame(progress_row, fg_color="transparent")
        macro_progress.grid(row=0, column=1, sticky="ne")
        self._protein_progress_value = ctk.CTkLabel(
            macro_progress,
            text="Protein 0.0g / 0.0g (0.0%)",
            font=("Arial", 12, "bold"),
            text_color="#1976d2",
            anchor="e",
            justify="right",
        )
        self._protein_progress_value.pack(anchor="e")
        self._carbs_progress_value = ctk.CTkLabel(
            macro_progress,
            text="Carbs 0.0g / 0.0g (0.0%)",
            font=("Arial", 12, "bold"),
            text_color="#ef6c00",
            anchor="e",
            justify="right",
        )
        self._carbs_progress_value.pack(anchor="e")
        self._fat_progress_value = ctk.CTkLabel(
            macro_progress,
            text="Fat 0.0g / 0.0g (0.0%)",
            font=("Arial", 12, "bold"),
            text_color="#8e24aa",
            anchor="e",
            justify="right",
        )
        self._fat_progress_value.pack(anchor="e")

        cal_row = ctk.CTkFrame(goal_panel, fg_color="transparent")
        cal_row.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkLabel(cal_row, text="Calories", font=("Arial", 12, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        cal_row.grid_columnconfigure(1, weight=1)

        self._goal_calories_entry = ctk.CTkEntry(cal_row, width=90, justify="right")
        self._goal_calories_entry.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self._goal_calories_entry.insert(0, f"{float(self.goal_calories_var.get() or 0):.1f}")

        def _set_goal_from_entry(event=None):
            if self._goal_sync_lock:
                return
            self._goal_sync_lock = True
            try:
                try:
                    v = float(self._goal_calories_entry.get().strip())
                except ValueError:
                    v = float(self.goal_calories_var.get() or 0)
                v = self._clamp(self._round1(v), 0.0, 5000.0)
                self.goal_calories_var.set(v)
                self._goal_calories_slider.set(v)
                self._goal_calories_entry.delete(0, "end")
                self._goal_calories_entry.insert(0, f"{v:.1f}")
                self.options.daily_calorie_goal = v
                self.options.save()
                self._update_goal_progress_ui()
            finally:
                self._goal_sync_lock = False

        def _set_goal_from_slider(v):
            if self._goal_sync_lock:
                return
            self._goal_sync_lock = True
            try:
                v = self._round1(v)
                self.goal_calories_var.set(v)
                self._goal_calories_entry.delete(0, "end")
                self._goal_calories_entry.insert(0, f"{v:.1f}")
                self.options.daily_calorie_goal = float(v)
                self.options.save()
                self._update_goal_progress_ui()
            finally:
                self._goal_sync_lock = False

        self._goal_calories_slider = ctk.CTkSlider(
            cal_row,
            from_=0,
            to=5000,
            number_of_steps=50000,  # 0.1 kcal steps
            command=_set_goal_from_slider,
        )
        self._goal_calories_slider.grid(row=0, column=1, sticky="ew", padx=(10, 10))
        self._goal_calories_slider.set(float(self.goal_calories_var.get() or 0))
        self._goal_calories_entry.bind("<Return>", _set_goal_from_entry)
        self._goal_calories_entry.bind("<FocusOut>", _set_goal_from_entry)

        macro_panel = ctk.CTkFrame(goal_panel, fg_color=("gray95", "gray22"), corner_radius=12)
        macro_panel.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkLabel(macro_panel, text="Macro split (%)", font=("Arial", 12, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6)
        )
        macro_panel.grid_columnconfigure(1, weight=1)

        def _macro_row(label, var, r, key):
            ctk.CTkLabel(macro_panel, text=label, font=("Arial", 12)).grid(
                row=r, column=0, sticky="w", padx=12, pady=6
            )
            slider = ctk.CTkSlider(
                macro_panel,
                from_=0,
                to=100,
                number_of_steps=1000,  # 0.1% steps
                command=lambda v: self._set_macro_split(key, v),
            )
            slider.grid(row=r, column=1, sticky="ew", padx=10, pady=6)
            slider.set(float(var.get() or 0))

            entry = ctk.CTkEntry(macro_panel, width=70, justify="right")
            entry.grid(row=r, column=2, sticky="e", padx=12, pady=6)
            entry.insert(0, f"{float(var.get() or 0):.1f}")

            def _from_entry(event=None):
                try:
                    v = float(entry.get().strip())
                except ValueError:
                    v = float(var.get() or 0)
                self._set_macro_split(key, v)
                slider.set(float(var.get() or 0))

            entry.bind("<Return>", _from_entry)
            entry.bind("<FocusOut>", _from_entry)
            return slider, entry

        self._macro_carbs_slider, self._macro_carbs_entry = _macro_row(
            "Carbs", self.macro_carbs_var, 1, "carbs"
        )
        self._macro_fat_slider, self._macro_fat_entry = _macro_row(
            "Fat", self.macro_fat_var, 2, "fat"
        )
        self._macro_protein_slider, self._macro_protein_entry = _macro_row(
            "Protein", self.macro_protein_var, 3, "protein"
        )

        # Normalize and persist macros at startup
        self._set_macro_split("carbs", float(self.macro_carbs_var.get() or 40.0))
        self._macro_carbs_slider.set(float(self.macro_carbs_var.get() or 0))
        self._macro_fat_slider.set(float(self.macro_fat_var.get() or 0))
        self._macro_protein_slider.set(float(self.macro_protein_var.get() or 0))

        ctk.CTkLabel(right, text="Meal history", font=("Arial", 20, "bold")).pack(
            anchor="w", pady=(0, 8)
        )

        self._history_area = ctk.CTkFrame(right, fg_color="transparent")
        self._history_area.pack(fill="both", expand=True)

        self._history_viewport = ctk.CTkFrame(self._history_area, fg_color="transparent")
        self._history_viewport.pack(fill="x", side="top", expand=False)
        self._history_viewport.pack_propagate(False)
        self._history_viewport.bind("<Configure>", self._sync_history_aspect)
        self._history_area.bind("<Configure>", self._sync_history_aspect)

        self._history_scroll = ctk.CTkScrollableFrame(
            self._history_viewport,
            fg_color=("gray95", "gray22"),
            corner_radius=12,
        )
        self._history_scroll.pack(fill="both", expand=True, padx=2, pady=2)

        self.refresh_history_panel()
        self.after_idle(self._sync_history_aspect)

    def toggle_record(self):
        if not self.recording:
            self.start_recording()
        else:
            self.stop_recording()

    def start_recording(self):
        self.recording = True
        self.audio_data = []
        self.record_btn.configure(text="■ Stop & Process", fg_color="#000000")
        self.status_label.configure(text="Listening to your meal...")
        
        def callback(indata, frames, time, status):
            self.audio_data.append(indata.copy())

        self.stream = sd.InputStream(samplerate=self.fs, channels=1, callback=callback)
        self.stream.start()

    def stop_recording(self):
        self.recording = False
        self.stream.stop()
        self.stream.close()
        self.record_btn.configure(text="● Record Edit", fg_color="#d32f2f")
        self.status_label.configure(text="Transcribing and analyzing...")
        
        # Run processing in a thread to keep UI responsive
        threading.Thread(target=self.process_audio).start() 

    def process_audio(self):
        try:
            if not self.audio_data:
                print("No audio data to process.")
                return

            # 1. Transcription
            audio_np = np.concatenate(self.audio_data, axis=0)
            wav.write("temp.wav", self.fs, audio_np)
            result_segments, _ = self.whisper.transcribe("temp.wav")
            segments = list(result_segments)
            user_text = " ".join([s.text for s in segments]) if segments else ""

            # 2. LLM Interpretation (Returns list of dicts)
            ingredients_list = self.query_llm_for_ingredients(user_text)
            self.current_ingredients = (
                ingredients_list if isinstance(ingredients_list, list) else []
            )

            # 3. Totals are always derived from the ingredients list (see compute_totals_from_ingredients)
            self.after(0, self.update_log_preview)
            self.after(0, lambda: self.save_btn.configure(state="normal"))
            self.after(0, lambda: self.status_label.configure(text="Update received."))
            
            # Check for "Done" to auto-save
            if "done" in user_text.lower():
                self.after(0, self.save_meal)

        except Exception as e:
            print(f"Critical Error in process_audio: {e}")

    def query_llm_for_ingredients(self, new_user_text):
        history_string = "\n".join(self.conversation_history)
        
        prompt = f"""
        You are a nutrition ingredient and weight estimator. 
        HISTORY: {history_string}
        USER SAYS: "{new_user_text}"
        
        TASK:
        1. Identify ingredients and auto-correct typos.
        2. Estimate an exact weight in GRAMS for every item. Multiple servings of an ingredient should be added into their total weight. 
        3. Never provide a range of values or comments in JSON outside of "corrections", and be conservative when possible.
        4. All names should be their singular names, so 2 slices of pizza should be item: "Pizza" and weight_g: 400. This assumes 200 per slice.

        RETURN ONLY A VALID JSON LIST OF OBJECTS AND VALUES:
        [
        {{"item": "ingredient name", "weight_g": 100, "correction": "none"}}
        ]
        """
        
        try:
            response = requests.post(
                "http://localhost:11434/api/generate", 
                json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
                timeout=45
            )
            
            # Check if Ollama even responded correctly
            if response.status_code != 200:
                print(f"Ollama Error: Status {response.status_code} - {response.text}")
                return []

            full_content = response.json().get("response", "")
            print(f"--- DEBUG: LLM RAW OUTPUT ---\n{full_content}\n---")

            # Use a non-greedy regex to find the FIRST balanced pair of square brackets
            # The [ ]? is the key here.
            match = re.search(r'\[\s*{.*?}\s*\]', full_content, re.DOTALL)
            
            # If that's too strict, use this more robust one that finds the first [ to the first ]
            if not match:
                match = re.search(r'\[.*?\]', full_content, re.DOTALL)
            
            if match:
                json_str = match.group(0)
                try:
                    ingredients_data = json.loads(json_str)
                    
                    # Success! Now update history
                    self.conversation_history.append(f"User: {new_user_text}")
                    # We save the cleaned JSON string to history to keep it tidy
                    self.conversation_history.append(f"Interpreted: {json_str}")
                    
                    return ingredients_data
                except json.JSONDecodeError:
                    print("Found brackets, but content inside was not valid JSON.")
                    return []
            else:
                print("Regex could not find a JSON list in the LLM response.")
                return []

        except json.JSONDecodeError as e:
            print(f"JSON Decode Error: {e}. Check if Ollama is outputting weird text.")
            return []
        except Exception as e:
            print(f"General LLM Error: {e}")
            return []
    def get_usda_data(self, query):
        default = {'kcal': 0, 'pro': 0, 'cho': 0, 'fat': 0}
        try:
            api_key = (self.options.usda_api_key or "").strip()
            if not api_key:
                return default
            url = f"https://api.nal.usda.gov/fdc/v1/foods/search?api_key={api_key}&query={query}&pageSize=1"
            res = requests.get(url, timeout=5)
            data = res.json()
            
            if not data.get('foods'):
                return default
                
            food = data['foods'][0]
            nutrients = default.copy()
            
            for n in food.get('foodNutrients', []):
                nid = n.get('nutrientId')
                val = n.get('value', 0)
                if nid == 1008: nutrients['kcal'] = val # Energy
                if nid == 1003: nutrients['pro'] = val  # Protein
                if nid == 1005: nutrients['cho'] = val  # Carbs
                if nid == 1004: nutrients['fat'] = val  # Fat
            return nutrients
        except:
            return default

    def update_log_preview(self):
        """Recompute preview from self.current_ingredients and refresh editable rows."""
        self.current_meal_data = self.compute_totals_from_ingredients(self.current_ingredients)
        self._apply_preview_totals(self.current_meal_data)
        self._rebuild_editable_ingredient_rows()
        self._update_goal_progress_ui()


    def save_meal(self):
        self.current_meal_data = self.compute_totals_from_ingredients(self.current_ingredients)
        success = self.db.save_to_log(self.current_meal_data, self.current_ingredients)

        if success:
            self.status_label.configure(text="Meal saved to log.")
            self.refresh_history_panel()
            self.recording = False
            self.record_btn.configure(text="● Record Meal", fg_color="#d32f2f")

            self.conversation_history = []
            self.current_ingredients = []
            self.current_meal_data = None
            self.save_btn.configure(state="disabled")

            self._preview_calorie_value.configure(text="—")
            self._preview_macro_row.configure(text="Protein — g   ·   Carbs — g   ·   Fat — g")
            self._clear_ingredient_rows()
            ctk.CTkLabel(
                self._preview_ingredients_frame,
                text="Log a meal to see ingredients.",
                font=("Arial", 12),
                text_color="gray60",
            ).pack(anchor="w", pady=4)
            self._update_goal_progress_ui()


def validate_startup_options():
    """
    Validate options.json + USDA API key before starting the UI.
    Returns: (is_valid: bool, errors: list[str])
    """
    opts = AppOptions()
    ok, errors = opts.validate()
    if not ok:
        return False, errors

    key = (opts.usda_api_key or "").strip()
    try:
        res = requests.get(
            "https://api.nal.usda.gov/fdc/v1/foods/search",
            params={"api_key": key, "query": "apple", "pageSize": 1},
            timeout=6,
        )
        if res.status_code != 200:
            return False, [f"USDA API key check failed (HTTP {res.status_code})."]
        payload = res.json()
        if isinstance(payload, dict) and payload.get("error"):
            return False, [f"USDA API key rejected: {payload.get('error')}"]
    except requests.RequestException as exc:
        return False, [f"Could not validate USDA key online: {exc}"]
    except ValueError:
        return False, ["USDA validation response could not be parsed as JSON."]

    return True, []


if __name__ == "__main__":
    is_valid, startup_errors = validate_startup_options()
    if not is_valid:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Invalid options",
            "Application startup blocked due to invalid configuration:\n\n"
            + "\n".join(f"- {e}" for e in startup_errors)
            + "\n\nPlease fix options.json and relaunch.",
        )
        root.destroy()
        sys.exit(1)

    app = CalorieTrackerApp()
    app.mainloop()