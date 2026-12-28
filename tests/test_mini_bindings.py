"""Break the generator itself, so comparing the ZIP to a second generation is insufficient."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

from mini_center import snapshots, templates

BOOKING = (
    ("markup", 'bindtap="chooseEarly"', 'bindtap="chooseLate"'),
    ("markup", 'bindtap="reserve"', 'bindtap="reset"'),
    ("markup", 'disabled="{{booked}}"', 'disabled="{{busy}}"'),
    ("markup", '{{message}}', '{{status}}'),
    ("markup", 'bindtap="reset"', 'bindtap="reset" disabled="{{booked}}"'),
    ("markup", '上午 10:00', '上午 09:00'),
    ("js", "selectSlot('14:00')", "selectSlot('10:00')"),
    ("js", " || this.data.booked", ""),
    ("js", "reset() {", "/* reset() */ clear() {"),
    ("js", "booked: true", "booked: false"),
)
CATALOG = (
    ("markup", ':for="{{items}}"', ':for="{{products}}"'),
    ("markup", ':key="id"', ':key="sku"'),
    ("markup", '{{item.price}}', '{{item.amount}}'),
    ("markup", '{{item.name}}', '{{name}}'),
    ("markup", '{{item.status}}', '{{item.stock}}'),
    ("markup", 'bindtap="showAll"', 'bindtap="showAvailable"'),
    ("js", 'price: 32', 'amount: 32'),
    ("js", 'id: 2', 'id: 1'),
    ("js", 'stock: 0', 'stock: 2'),
    ("js", 'item.stock > 0', 'item.stock >= 0'),
    ("js", 'showAvailable() {', '/* showAvailable() */ missing() {'),
    ("js", 'data: {items: goods}', 'data: {rows: goods}'),
)


def cases():
    for target, prefix, other in (("wechat", "wx", "tt"), ("douyin", "tt", "wx")):
        for kind, samples in (("booking", BOOKING), ("catalog", CATALOG)):
            for fault in samples:
                yield target, kind, fault
        yield target, "catalog", ("markup", prefix+":for", other+":for")
        yield target, "catalog", ("markup", prefix+":key", other+":key")


@contextmanager
def broken(target, kind, fault):
    original = templates.sources
    def generate(platform, template, color):
        files = original(platform, template, color)
        if (platform, template) == (target, kind):
            part, old, new = fault
            ext = "js" if part == "js" else {"wechat":"wxml", "douyin":"ttml"}[platform]
            name = "pages/home/index." + ext
            assert old in files[name]
            files[name] = files[name].replace(old, new, 1)
        return files
    with patch.object(templates, "sources", generate):
        yield


class BindingContract(unittest.TestCase):
    def test_positive(self):
        for target in ("wechat", "douyin"):
            for template in ("booking", "catalog"):
                for color in ("jade", "blue"):
                    snapshots.validate(templates.bundle(target, template, color), target, template, color)

    def test_generator_faults(self):
        for target, kind, fault in cases():
            with self.subTest(target=target, kind=kind, fault=fault), broken(target, kind, fault):
                data = templates.bundle(target, kind)
                self.assertEqual(data, templates.bundle(target, kind))
                with self.assertRaises(ValueError):
                    snapshots.validate(data, target, kind, "jade")
