"""Tests for ALTO XML generation: element IDs and page order."""
import json
import os
import xml.etree.ElementTree as ET

from PIL import Image

from utils.config import CoreConfig

NS = {"a": "http://www.loc.gov/standards/alto/ns-v3#"}
PROJECT = "p155_0020_0001_0002_d001"


def textract_json(lines):
    """Minimal Textract response: one LINE block per entry in lines, each with its WORDs."""
    blocks, words = [], []
    for li, line_words in enumerate(lines):
        ids = []
        for text in line_words:
            wid = f"w{len(words)}"
            ids.append(wid)
            words.append({
                "BlockType": "WORD", "Id": wid, "Text": text, "Confidence": 99.0,
                "Geometry": {"BoundingBox": {"Left": 0.1 * len(ids), "Top": 0.1 * (li + 1), "Width": 0.05, "Height": 0.02}},
            })
        blocks.append({
            "BlockType": "LINE", "Id": f"l{li}",
            "Geometry": {"BoundingBox": {"Left": 0.0, "Top": 0.1 * (li + 1), "Width": 0.5, "Height": 0.02}},
            "Relationships": [{"Type": "CHILD", "Ids": ids}],
        })
    return {"Blocks": blocks + words}


def build_project(monkeypatch, tmp_path, pages):
    folders = {k: str(tmp_path / k) for k in [
        "local_input_folder", "processed_folder", "core_folders", "logs_folder", "failed_jobs_folder",
        "text_folder", "json_folder", "images_folder", "json_sorter", "text_sorter",
        "failed_folder", "images_sorter", "failed_ocr_folder", "low_confidence_folder",
        "input_folder", "output_folder",
    ]}
    values = dict(CoreConfig.requiredValues())
    monkeypatch.setattr(CoreConfig, "requiredFolders", staticmethod(lambda: folders))
    monkeypatch.setattr(CoreConfig, "requiredValues", staticmethod(lambda: values))
    for p in folders.values():
        os.makedirs(p, exist_ok=True)

    # Same layout sort.py produces: <folder>/<batch>/<project>/<project>-<page>.<ext>
    for page in pages:
        name = f"{PROJECT}-{page}"
        for key, ext in (("json_folder", ".json"), ("text_folder", ".txt"), ("images_folder", ".jpg")):
            d = os.path.join(folders[key], "batch1", PROJECT)
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, name + ext)
            if ext == ".json":
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(textract_json([["Hello", "world"], ["second", "line", "here"]]), f)
            elif ext == ".txt":
                with open(path, "w", encoding="utf-8") as f:
                    f.write("Hello world")
            else:
                Image.new("RGB", (200, 100)).save(path)

    from utils.alto import AltoGenerator
    AltoGenerator()
    xml_path = os.path.join(folders["processed_folder"], "batch1", PROJECT, f"{PROJECT}.xml")
    return ET.parse(xml_path).getroot()


def test_element_ids_build_on_parent_ids(monkeypatch, tmp_path):
    root = build_project(monkeypatch, tmp_path, ["0001", "0002"])
    pages = root.findall("a:Layout/a:Page", NS)

    # Page IDs keep the full file name
    assert [p.get("ID") for p in pages] == [f"{PROJECT}-0001", f"{PROJECT}-0002"]

    # Every element's ID is its parent's ID + "_" + its own short ID
    short = {"ComposedBlock": "cb", "TextBlock": "b", "TextLine": "l", "String": "s"}
    for page in pages:
        print_space = page.find("a:PrintSpace", NS)
        checked = 0
        stack = [(child, page.get("ID")) for child in print_space]
        while stack:
            el, parent_id = stack.pop()
            tag = el.tag.split("}")[1]
            if tag == "SP":
                continue
            own = el.get("ID")[len(parent_id) + 1:]
            assert el.get("ID").startswith(parent_id + "_"), el.get("ID")
            assert own.startswith(short[tag]) and own[len(short[tag]):].isdigit(), el.get("ID")
            checked += 1
            stack.extend((child, el.get("ID")) for child in el)
        assert checked


def test_element_ids_match_agreed_format(monkeypatch, tmp_path):
    root = build_project(monkeypatch, tmp_path, ["0001", "0002"])
    page = root.findall("a:Layout/a:Page", NS)[1]
    ids = [el.get("ID") for el in page.iter() if el.get("ID")]
    p = f"{PROJECT}-0002"
    assert ids == [
        p,
        f"{p}_cb0", f"{p}_cb0_b0", f"{p}_cb0_b0_l0", f"{p}_cb0_b0_l0_s0", f"{p}_cb0_b0_l0_s1",
        # String numbers carry on across lines within a page, as before
        f"{p}_cb1", f"{p}_cb1_b1", f"{p}_cb1_b1_l1", f"{p}_cb1_b1_l1_s2", f"{p}_cb1_b1_l1_s3", f"{p}_cb1_b1_l1_s4",
    ]


def test_element_ids_are_unique_across_pages(monkeypatch, tmp_path):
    root = build_project(monkeypatch, tmp_path, ["0001", "0002", "0003"])
    ids = [el.get("ID") for el in root.iter() if el.get("ID")]
    assert len(ids) == len(set(ids))


def test_pages_are_in_page_number_order(monkeypatch, tmp_path):
    root = build_project(monkeypatch, tmp_path, ["0010", "0002", "0001", "0003"])
    numbers = [p.get("ID").rsplit("-", 1)[1] for p in root.findall("a:Layout/a:Page", NS)]
    assert numbers == ["0001", "0002", "0003", "0010"]


def test_page_sort_key_orders_numerically():
    import random
    from utils.alto import AltoGenerator
    expected = [f"{PROJECT}-{n:04d}" for n in range(1, 1001)] + [f"{PROJECT}-10000"]
    shuffled = expected[:]
    random.Random(0).shuffle(shuffled)
    assert sorted(shuffled, key=AltoGenerator.page_sort_key) == expected


def test_spaces_start_where_words_end(monkeypatch, tmp_path):
    root = build_project(monkeypatch, tmp_path, ["0001", "0002"])
    for line in root.iter(f"{{{NS['a']}}}TextLine"):
        children = list(line)
        for i, el in enumerate(children):
            if el.tag.endswith("}SP"):
                prev, nxt = children[i - 1], children[i + 1]
                word_end = int(prev.get("HPOS")) + int(prev.get("WIDTH"))
                assert int(el.get("HPOS")) == word_end
                assert int(el.get("HPOS")) + int(el.get("WIDTH")) == int(nxt.get("HPOS"))


def test_spaces_with_real_coordinates():
    """Coordinates taken from a real page: 'editor, Irish' at HPOS 302 / 474 on a 2538 px wide image."""
    import xml.etree.ElementTree as ET
    from utils.alto import AltoGenerator

    width, height = 2538, 3262
    def word(wid, text, left_px, width_px):
        return {"BlockType": "WORD", "Id": wid, "Text": text, "Confidence": 100.0,
                "Geometry": {"BoundingBox": {"Left": (left_px - 0.5) / width, "Top": 354 / height,
                                             "Width": (width_px - 0.5) / width, "Height": 50 / height}}}
    data = {"Blocks": [
        {"BlockType": "LINE", "Id": "L", "Relationships": [{"Type": "CHILD", "Ids": ["a", "b"]}],
         "Geometry": {"BoundingBox": {"Left": 302 / width, "Top": 353 / height, "Width": 0.2, "Height": 0.02}}},
        word("a", "editor,", 302, 158),
        word("b", "Irish", 474, 101),
    ]}
    print_space = ET.Element("PrintSpace")
    gen = AltoGenerator.__new__(AltoGenerator)
    gen.calculate_positions(data, width, height, print_space, 0, -1, 0, f"{PROJECT}-0002")

    first, sp, second = list(print_space.find("ComposedBlock/TextBlock/TextLine"))
    assert (first.get("HPOS"), first.get("WIDTH")) == ("302", "158")
    assert (sp.get("HPOS"), sp.get("WIDTH")) == ("460", "14")   # was HPOS="158"
    assert second.get("HPOS") == "474"
