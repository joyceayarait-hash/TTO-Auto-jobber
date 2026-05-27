from __future__ import annotations

from tiktok_auto.scrape.extract import extract_from_html


def test_extract_empty_html_returns_empty():
    assert extract_from_html("") == {}
    assert extract_from_html("   ") == {}


def test_extract_simple_label_value_pair():
    html = """
    <div class="x text-gray-11 y font-semibold z">项目名称</div>
    <div class="text-gray-9 mt-4">Clash of Crittera_Spark_02</div>
    """
    assert extract_from_html(html) == {"项目名称": "Clash of Crittera_Spark_02"}


def test_extract_multiple_fields_preserves_order_and_collects_all():
    html = """
    <div>
      <div class="text-gray-11 font-semibold">项目名称</div>
      <div class="text-gray-9 mt-4">P1</div>
    </div>
    <div>
      <div class="text-gray-11 font-semibold">项目国家/地区</div>
      <div class="text-gray-9 mt-4">美国</div>
    </div>
    <div>
      <div class="text-gray-11 font-semibold">达人类别</div>
      <div class="text-gray-9 mt-4">游戏</div>
    </div>
    """
    out = extract_from_html(html)
    assert out == {
        "项目名称": "P1",
        "项目国家/地区": "美国",
        "达人类别": "游戏",
    }


def test_extract_ignores_label_without_matching_value_sibling():
    # Label exists but next sibling is not a value div
    html = """
    <div class="text-gray-11 font-semibold">x</div>
    <div class="other-class">should not match</div>
    """
    assert extract_from_html(html) == {}


def test_extract_first_label_wins_on_duplicates():
    html = """
    <div class="text-gray-11 font-semibold">项目名称</div><div class="text-gray-9 mt-4">first</div>
    <div class="text-gray-11 font-semibold">项目名称</div><div class="text-gray-9 mt-4">second</div>
    """
    assert extract_from_html(html) == {"项目名称": "first"}


def test_extract_multiline_value_preserved_with_newlines():
    html = """
    <div class="text-gray-11 font-semibold">视频指南</div>
    <div class="text-gray-9 mt-4">1. line one
2. line two
3. line three</div>
    """
    out = extract_from_html(html)
    assert "视频指南" in out
    assert "line one" in out["视频指南"]
    assert "line three" in out["视频指南"]


def test_extract_requires_all_classes_in_label():
    # Has text-gray-11 but missing font-semibold
    html = """
    <div class="text-gray-11">项目名称</div>
    <div class="text-gray-9 mt-4">value</div>
    """
    assert extract_from_html(html) == {}


def test_extract_real_tiktok_panel_snippet():
    label_cls = "text-gray-11 text-14 leading-22 font-semibold"
    value_cls = "text-gray-9 text-14 leading-22 mt-4"
    html = (
        f'<div class="{label_cls}">项目名称</div>'
        f'<div class="{value_cls}">Clash of Crittera_Spark_02</div>'
        f'<div class="{label_cls}">项目描述</div>'
        f'<div class="{value_cls}">Clash of Critters is coming soon.</div>'
    )
    out = extract_from_html(html)
    assert out == {
        "项目名称": "Clash of Crittera_Spark_02",
        "项目描述": "Clash of Critters is coming soon.",
    }
