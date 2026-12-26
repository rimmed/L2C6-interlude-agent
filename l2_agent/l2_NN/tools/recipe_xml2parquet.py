"""
L2J Mobius recipes (data/Recipes.xml) to Parquet: one row per recipe.

``id`` is the number the packets carry (RequestRecipeItemMakeSelf), ``item_id`` the recipe as an item in the bag.
"""
import argparse
import xml.etree.ElementTree as ET

import pandas as pd


def parse_recipe(item: ET.Element) -> dict:
    use = {s.attrib["name"]: int(s.attrib["value"]) for s in item.findall("statUse")}
    made = item.find("production")
    return {
        "id": int(item.attrib["id"]),
        "item_id": int(item.attrib["recipeId"]),
        "name": item.attrib["name"],
        "level": int(item.attrib["craftLevel"]),  # of the skill Create Item (dwarven) or Common Craft
        "dwarven": item.attrib["type"] == "dwarven",
        "success_rate": int(item.attrib["successRate"]),
        "product_id": int(made.attrib["id"]),
        "product_count": int(made.attrib["count"]),
        "mp": use.get("MP", 0),
        "hp": use.get("HP", 0),
        "ingredients": [{"item_id": int(i.attrib["id"]), "count": int(i.attrib["count"])}
                        for i in item.findall("ingredient")],
    }


def process_file(input_xml: str, output_parquet: str) -> None:
    rows = [parse_recipe(item) for item in ET.parse(input_xml).getroot().findall("item")]
    pd.DataFrame(rows).to_parquet(output_parquet, engine="pyarrow", index=False)
    print(f"{len(rows)} recipes saved to {output_parquet}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="L2J Mobius Recipes.xml to Parquet Converter.")
    parser.add_argument("-i", "--input", required=True, help="The recipe file (.../data/Recipes.xml)")
    parser.add_argument("-o", "--output", default="l2jc6_recipes.parquet", help="Output Parquet file")
    args = parser.parse_args()
    process_file(args.input, args.output)
