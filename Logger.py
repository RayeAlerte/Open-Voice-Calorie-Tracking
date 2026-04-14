import json
import os
from datetime import datetime

class FoodLogger:
    def __init__(self, filename="food_log.json"):
        self.filename = filename

    def save_to_log(self, meal_data, ingredients):
        """
        Appends the meal to the master JSON database.
        """
        if not meal_data or not ingredients:
            return False

        log_entry = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_macros": {
                "calories": round(meal_data['calories'], 2),
                "protein": round(meal_data['protein'], 2),
                "carbs": round(meal_data['carbs'], 2),
                "fat": round(meal_data['fat'], 2)
            },
            "ingredients": ingredients
        }

        data = self.load_all()
        data.append(log_entry)

        with open(self.filename, "w") as f:
            json.dump(data, f, indent=4)
        return True

    def load_all(self):
        """Reads the master database."""
        if os.path.exists(self.filename):
            try:
                with open(self.filename, "r") as f:
                    return json.load(f)
            except json.JSONDecodeError:
                return []
        return []