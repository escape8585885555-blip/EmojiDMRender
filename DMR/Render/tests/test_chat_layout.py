import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from DMR.Render.engines.ass_render import render_plan_to_ass
from DMR.Render.layout import LayoutCompiler, RenderEvent, RenderPlan
from DMR.Render.sprite.atlas import EventScanner, build_atlas


class ChatLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def compile(self, messages, *, start=0, duration=4, previous=None,
                engine="ass_render", cards=None, **options):
        epoch = 1800000000
        records = [dict(type="meta", schema=1, segment_start_time=epoch + start)]
        for t, content in messages:
            records.append(dict(type="danmaku", received_at=epoch + t,
                                uname="小雨", content=content))
        source = self.root / "events.jsonl"
        source.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
        video = SimpleNamespace(resolution=(540, 960), duration=duration, segment_id=start)
        cfg = dict(danmaku={"layout": "chat", "fontsize": 30, "speed": 240, **options},
                   include_events=["danmaku"] if cards is None else None, cards=cards)
        result = LayoutCompiler(cfg, engine).compile(
            video, str(source), previous_state=previous, work_dir=str(self.root)
        )
        return RenderPlan.load(result.render_plan_path), result

    def test_default_and_template(self):
        plan, _ = self.compile([(0, "你好")], layout="r2l")
        event, = plan.events
        self.assertEqual(event["track"], "r2l")
        self.assertEqual(event["visual"]["text"], "你好")
        self.assertGreater(event["path"][0][1], event["path"][-1][1])
        plan, _ = self.compile([(0, "你好"), (1, "屏蔽")],
                               template="[{uname}] {content}", filter_keywords=["屏蔽"])
        self.assertEqual([e["visual"]["text"] for e in plan.events], ["[小雨] 你好"])

    def test_batch_push_and_expiry(self):
        plan, result = self.compile([(0, "一"), (.91, "二"), (.92, "三")], chat_duration=2)
        self.assertEqual(result.track_stats["chat"]["accepted"], 3)
        first, second, last = plan.events
        self.assertEqual(first["visual"]["text"], "小雨：一")
        self.assertEqual(first["path"][-1][0], 2)
        self.assertEqual(second["path"][0][0], last["path"][0][0])
        self.assertEqual([e["path"][-1][2] for e in plan.events], [840, 880, 920])
        self.assertFalse(result.next_state.events)

    def test_card_gutters_and_long_text(self):
        cards = dict(width=["100px", "20%"], margin_x=["5px", "15px"])
        plan, _ = self.compile([(0, "长" * 100)], cards=cards)
        event, = plan.events
        self.assertEqual(event["path"][0][1], 115)
        self.assertLessEqual(115 + event["bounds"]["width"], 540 - 108 - 15 - 10)
        self.assertTrue(event["visual"]["text"].endswith("…"))
        cards["superchat"] = {"enable": False}
        plan, _ = self.compile([(0, "一")], cards=cards)
        self.assertEqual(plan.events[0]["path"][0][1], 10)

    def test_burst_keeps_newest_rows_and_counts_drops(self):
        messages = [(0, str(i)) for i in range(100)]
        plan, result = self.compile(messages, vertical_ratio=.1)
        self.assertEqual([e["visual"]["text"] for e in plan.events], ["小雨：98", "小雨：99"])
        self.assertEqual(result.dropped_count, 98)
        self.assertEqual(result.event_count, 2)

    def test_no_horizontal_space_and_vip_border(self):
        plan, result = self.compile([(0, "一")], cards={"width": "50%"})
        self.assertFalse(plan.events)
        self.assertEqual(result.dropped_count, 1)
        plan, _ = self.compile([(0, "长" * 100)], cards={"width": "20%"},
                               vip_users={"小雨": "#112233"})
        event, = plan.events
        self.assertIn("pill", event["visual"])
        self.assertLessEqual(event["bounds"]["width"], 540 - 2 * (108 + 20))

    def test_expiry_during_push(self):
        plan, _ = self.compile([(0, "一"), (.91, "二")], chat_duration=1)
        end = plan.events[0]["path"][-1]
        self.assertAlmostEqual(end[0], 1)
        self.assertAlmostEqual(end[2], 910, places=3)

    def test_segment_cut_during_push(self):
        first, state = self.compile([(0, "一"), (.91, "二")], duration=1)
        second, _ = self.compile([], start=1, previous=state.next_state.to_dict())
        self.assertEqual(first.events[0]["path"][-1][1:], second.events[0]["path"][0][1:])
        self.assertEqual([e["visual"]["text"] for e in second.events], ["小雨：一", "小雨：二"])
        self.assertEqual(second.events[0]["path"][-1][2], 880)

    def test_fade_in_ass_and_sprite_scanner(self):
        for engine in ("ass_render", "cpu_render", "gpu_render"):
            with self.subTest(engine=engine):
                plan, _ = self.compile([(0, "一"), (.91, "二"), (1.8, "三")],
                                       vertical_ratio=.11, engine=engine)
                event = plan.events[0]
                path = event["path"]
                self.assertAlmostEqual(path[-1][2], event["visual"]["motion"]["chat_top"])
                if engine == "ass_render":
                    target = self.root / "test.ass"
                    render_plan_to_ass(plan.to_dict(), str(target), width=540, height=960)
                    self.assertIn(r"\fade(0,255,255,", target.read_text(encoding="utf-8"))
                else:
                    atlas = build_atlas(plan.to_dict(), emoticon_dir=self.root)
                    scanner = EventScanner([RenderEvent.from_mapping(atlas["events"][0])])
                    midpoint = (path[-1][0] + path[-2][0]) / 2
                    alpha = scanner.visible(midpoint)[0][-1]
                    self.assertTrue(0 < alpha < 255)
                    self.assertFalse(scanner.visible(path[-1][0] + 0.01))
