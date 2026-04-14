import json
import os
import re


class AppOptions:
    def __init__(self, filename="options.json"):
        self.filename = filename
        self.usda_api_key = ""
        self.daily_calorie_goal = 1400.0
        self.macro_split = {"carbs": 40.0, "fat": 30.0, "protein": 30.0}
        self.load()

    def load(self):
        if not os.path.exists(self.filename):
            self.save()
            return
        try:
            with open(self.filename, "r") as f:
                data = json.load(f) or {}
        except (json.JSONDecodeError, OSError):
            data = {}

        self.usda_api_key = str(data.get("usda_api_key", self.usda_api_key) or "")
        try:
            self.daily_calorie_goal = float(
                data.get("daily_calorie_goal", self.daily_calorie_goal) or self.daily_calorie_goal
            )
        except (TypeError, ValueError):
            pass

        ms = data.get("macro_split") or {}
        if isinstance(ms, dict):
            for k in ("carbs", "fat", "protein"):
                try:
                    self.macro_split[k] = float(ms.get(k, self.macro_split[k]) or self.macro_split[k])
                except (TypeError, ValueError):
                    pass

        # normalize to 1 decimal and sum ~ 100
        total = sum(float(self.macro_split.get(k, 0)) for k in ("carbs", "fat", "protein"))
        if total <= 0:
            self.macro_split = {"carbs": 40.0, "fat": 30.0, "protein": 30.0}
        else:
            # scale to 100 then round; final bucket absorbs rounding.
            scaled = {k: (float(self.macro_split[k]) / total) * 100.0 for k in ("carbs", "fat", "protein")}
            carbs = round(scaled["carbs"], 1)
            fat = round(scaled["fat"], 1)
            protein = round(100.0 - carbs - fat, 1)
            self.macro_split = {"carbs": carbs, "fat": fat, "protein": protein}

        self.daily_calorie_goal = round(max(self.daily_calorie_goal, 0.0), 1)

    def save(self):
        data = {
            "usda_api_key": self.usda_api_key,
            "daily_calorie_goal": round(float(self.daily_calorie_goal), 1),
            "macro_split": {
                "carbs": round(float(self.macro_split.get("carbs", 0.0)), 1),
                "fat": round(float(self.macro_split.get("fat", 0.0)), 1),
                "protein": round(float(self.macro_split.get("protein", 0.0)), 1),
            },
        }
        with open(self.filename, "w") as f:
            json.dump(data, f, indent=4)

    def validate(self):
        """
        Validate local options shape/values (does not call external APIs).
        Returns: (is_valid: bool, errors: list[str])
        """
        errors = []

        key = (self.usda_api_key or "").strip()
        if not key:
            errors.append("USDA API key is missing in options.json.")
        elif not re.fullmatch(r"[A-Za-z0-9_-]{20,}", key):
            errors.append("USDA API key format looks invalid (expected long token-like string).")

        try:
            goal = float(self.daily_calorie_goal)
            if goal <= 0:
                errors.append("Daily calorie goal must be greater than 0.")
        except (TypeError, ValueError):
            errors.append("Daily calorie goal must be numeric.")

        required = ("carbs", "fat", "protein")
        values = {}
        for k in required:
            if k not in self.macro_split:
                errors.append(f"Macro split missing '{k}'.")
                continue
            try:
                values[k] = float(self.macro_split[k])
            except (TypeError, ValueError):
                errors.append(f"Macro '{k}' must be numeric.")
                continue
            if values[k] < 0 or values[k] > 100:
                errors.append(f"Macro '{k}' must be between 0 and 100.")

        if len(values) == 3:
            total = round(values["carbs"] + values["fat"] + values["protein"], 1)
            if abs(total - 100.0) > 0.1:
                errors.append(f"Macro split must total 100.0 (currently {total:.1f}).")

        return (len(errors) == 0, errors)

