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


def bundle(target):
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
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, source in sorted(files.items()):
            entry = ZipInfo(path)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source.encode())
    return buf.getvalue()
