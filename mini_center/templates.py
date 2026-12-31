"""Fixed offline source templates only. No package scripts, platform APIs or accounts."""
import io
import json
from zipfile import ZipFile, ZipInfo

TARGETS = {"wechat": ("wxml", "wxss"), "douyin": ("ttml", "ttss")}
PAGE = "pages/home/index"
MARKUP = """<view class="screen">
  <text class="heading">预约体验</text>
  <text>模拟时段 · 仅本页有效</text>
  <button bindtap="chooseEarly" disabled="{{booked}}">上午 10:00</button>
  <button bindtap="chooseLate" disabled="{{booked}}">下午 14:00</button>
  <text>{{message}}</text>
  <button type="primary" bindtap="reserve" disabled="{{booked}}">模拟预约</button>
  <button bindtap="reset">重置</button>
</view>
"""
STYLE = """.screen { padding: 48rpx; color: #163332; }
.heading { font-size: 48rpx; font-weight: bold; }
text { display: block; margin: 24rpx 0; }
button { margin-top: 22rpx; }
"""
LOGIC = """Page({
  data: { slot: '', booked: false, message: '请先选择时段' },
  chooseEarly() { this.selectSlot('10:00') },
  chooseLate() { this.selectSlot('14:00') },
  selectSlot(slot) {
    if (!this.data.booked) this.setData({ slot, message: '已选 ' + slot })
  },
  reserve() {
    if (!this.data.slot || this.data.booked) return
    this.setData({ booked: true, message: '模拟预约成功 ' + this.data.slot })
  },
  reset() { this.setData({ slot: '', booked: false, message: '请先选择时段' }) }
})
"""


EVENING_MARKUP = MARKUP.replace(
    "  <text>{{message}}",
    '  <button bindtap="chooseEvening" disabled="{{booked}}">晚上 18:00</button>\n  <text>{{message}}',
)
EVENING_LOGIC = LOGIC.replace(
    "  selectSlot(slot)", "  chooseEvening() { this.selectSlot('18:00') },\n  selectSlot(slot)"
)
TEMPLATES = {"booking": "预约", "catalog": "商品目录", "booking3": "三时段预约"}
COLORS = {"jade": "#163332", "blue": "#214b96"}
CATALOG_MARKUP = """<view class="screen">
  <text class="heading">商品目录</text>
  <text>全部为模拟数据 · 不产生订单</text>
  <button bindtap="showAll">全部商品</button>
  <button bindtap="showAvailable">仅看有货</button>
  <view class="item" LOOP:for="{{items}}" LOOP:key="id">
    <text>{{item.name}} · {{item.price}} 元 · {{item.status}}</text>
  </view>
</view>
"""
CATALOG_LOGIC = """const goods = [
  {id: 1, name: '便签本', price: 8, status: '有货', stock: 3},
  {id: 2, name: '帆布袋', price: 32, status: '暂缺', stock: 0}
]
Page({
  data: {items: goods},
  showAll() { this.setData({items: goods}) },
  showAvailable() { this.setData({items: goods.filter(item => item.stock > 0)}) }
})
"""


def sources(target, template, color):
    markup, style = TARGETS[target]
    files = {
        "project.config.json": json.dumps(dict(projectname="demo-" + target, compileType="miniprogram")),
        "app.json": json.dumps(dict(pages=[PAGE], window=dict(navigationBarTitleText="预约体验"))),
        "app.js": "App({})\n",
        PAGE + ".json": "{}\n",
        PAGE + ".js": LOGIC,
        PAGE + "." + markup: MARKUP,
        PAGE + "." + style: STYLE,
    }
    if template not in TEMPLATES or color not in COLORS:
        raise ValueError("不支持的模板或配色")
    if template == "booking3":
        files[PAGE + ".js"] = EVENING_LOGIC
        files[PAGE + "." + markup] = EVENING_MARKUP
    if template == "catalog":
        files[PAGE + ".js"] = CATALOG_LOGIC
        files[PAGE + "." + markup] = CATALOG_MARKUP.replace("LOOP", "wx" if target == "wechat" else "tt")
        files["app.json"] = json.dumps(dict(pages=[PAGE], window=dict(navigationBarTitleText="商品目录")))
    files[PAGE + "." + style] = STYLE.replace(COLORS["jade"], COLORS[color])
    return files


def bundle(target, template="booking", color="jade"):
    files = sources(target, template, color)
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, source in sorted(files.items()):
            entry = ZipInfo(path)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source.encode())
    return buf.getvalue()
