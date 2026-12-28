"""Independent contract for reviewed, fixed pages. Never interpret project JS."""
from hashlib import sha256
from xml.etree import ElementTree as ET

from cognitive_os.studio_tools import require

# Deliberately not computed from templates.py. Review data and handlers before
# accepting even a formatting change. See BINDING-PLAN.md for the audited behavior.
LOGIC_SHA256 = {
    "booking3": "310885974d43ed38e67e4fce1340169a132a4418729deb5f84bda829cfa2ead6",
    "booking": "ed73aa25db4b760009469369def05c15da4a00961143cd68afbb46fd6865879e",
    "catalog": "44c8cb801e4ce47b3ec310a97e76af825ee52abb65e34184a85ca3062c50cebd",
}
PLATFORMS = {"wechat": ("wx", "wxml", "wxss"), "douyin": ("tt", "ttml", "ttss")}
TITLES = {"booking3": "预约体验", "booking": "预约体验", "catalog": "商品目录"}


def _node(element, tag, attrs, text="", children=0):
    require(element.tag == tag and element.attrib == attrs and len(element) == children
            and (element.text or "").strip() == text and not (element.tail or "").strip(),
            "内置页面的结构、事件或数据绑定不符")


def _booking(root, evening):
    _node(root[1], "text", {}, "模拟时段 · 仅本页有效")
    for index, event, label in ((2, "chooseEarly", "上午 10:00"), (3, "chooseLate", "下午 14:00")):
        _node(root[index], "button", {"bindtap": event, "disabled": "{{booked}}"}, label)
    if evening:
        _node(root[4], "button", {"bindtap": "chooseEvening", "disabled": "{{booked}}"}, "晚上 18:00")
    _node(root[-3], "text", {}, "{{message}}")
    _node(root[-2], "button", {"type": "primary", "bindtap": "reserve", "disabled": "{{booked}}"}, "模拟预约")
    _node(root[-1], "button", {"bindtap": "reset"}, "重置")


def _catalog(root, prefix):
    _node(root[1], "text", {}, "全部为模拟数据 · 不产生订单")
    _node(root[2], "button", {"bindtap": "showAll"}, "全部商品")
    _node(root[3], "button", {"bindtap": "showAvailable"}, "仅看有货")
    # Only the expected platform prefix is bound by the wrapper below.
    namespace = "{urn:mini:" + prefix + "}"
    _node(root[4], "view", {"class": "item", namespace+"for": "{{items}}", namespace+"key": "id"},
          children=1)
    _node(root[4][0], "text", {}, "{{item.name}} · {{item.price}} 元 · {{item.status}}")


def check_page(target, template, extensions, title, markup, script):
    prefix, view_ext, style_ext = PLATFORMS[target]
    require(extensions == (view_ext, style_ext) and title == TITLES[template], "平台或页面名称不符")
    require(sha256(script).hexdigest() == LOGIC_SHA256[template], "页面逻辑与已复核版本不符")
    # This is a small XML-compatible subset, not a general WXML/TTML parser.
    require(len(markup) <= 4096 and not any(x in markup for x in (b"xmlns", b"<!", b"<?", b"&")),
            "内置页面使用未复核语法")
    try:
        wrapper = ET.fromstring(f'<page xmlns:{prefix}="urn:mini:{prefix}">{markup.decode()}</page>')
    except ET.ParseError as exc:
        raise ValueError("页面标记或平台指令不符") from exc
    _node(wrapper, "page", {}, children=1)
    root = wrapper[0]
    _node(root, "view", {"class": "screen"}, children={"booking": 7, "booking3": 8, "catalog": 5}[template])
    _node(root[0], "text", {"class": "heading"}, title)
    if template in ("booking", "booking3"):
        _booking(root, template == "booking3")
    else:
        _catalog(root, prefix)
