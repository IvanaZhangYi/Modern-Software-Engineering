import threading

from cockpit import agent_react as A
from cockpit import protocol as P
from cockpit.arbiter import Arbiter, make_request


class FakeExecutor:
    """用真实仲裁器模拟 MQTT：request 直接得到裁决结果。"""

    def __init__(self):
        self.arb = Arbiter(request_ttl_ms=10**9)
        self.recs = []
        self.t = 1_000_000

    def get_state(self):
        return {"device": dict(self.arb.state), "holds": self.arb.active_holds(self.t)}

    def request(self, device, action, value):
        req = make_request("assistant", "passenger_explicit", device, action, value, "test")
        d = self.arb.decide(req, now=self.t)
        return {k: d[k] for k in ("outcome", "value", "note", "blocked_by", "hold_s")}

    def recommend(self, actions, reason):
        self.recs.append(actions)
        return {"outcome": "recommended", "recommendation_id": f"r{len(self.recs)}"}


class ScriptedLLM:
    """按脚本返回工具调用；记录每一轮看到的最后一条消息，用来断言模型拿到了观察结果。"""
    source, model = "cloud", "fake"

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def step(self, messages):
        self.seen.append(messages[-1])
        calls, content = self.script.pop(0)
        return {"content": content, "tool_calls": [{"id": f"c{i}", "name": n, "arguments": a}
                                                   for i, (n, a) in enumerate(calls)]}


def test_multi_round_sees_arbiter_rejection_and_adapts():
    ex = FakeExecutor()
    # 安全智能体占用了风量（模拟仲裁结果被拒绝的情况）
    ex.arb.decide(make_request("safety", "safety", "hvac", "fan", 2, "x"), now=ex.t)
    llm = ScriptedLLM([
        ([("get_cabin_state", {})], ""),
        ([("request_action", {"device": "hvac", "action": "fan", "value": 6}),
          ("request_action", {"device": "hvac", "action": "air_mode", "value": "fresh"})], ""),
        ([("request_action", {"device": "hvac", "action": "fan", "value": 7})], ""),   # 被拒后再试：护栏跳过
        ([], "已切换外循环；风量被安全功能占用，暂时不能调整。"),
    ])
    traces = []
    r = A.run("有点闷，风大一点再开外循环", ex, seat="front_passenger", llm=llm, on_trace=traces.append)
    assert r["rounds"] == 4 and r["reply"].startswith("已切换外循环")
    obs = [e for e in traces if e["type"] == "observation"]
    assert obs[1]["observation"]["outcome"] == "rejected"
    assert obs[1]["observation"]["blocked_by"]["priority"] == "safety"
    assert obs[2]["observation"]["outcome"] == "executed"
    assert obs[3]["observation"]["outcome"] == "skipped"
    # 第 3 轮模型看到的最后一条消息就是上一轮的观察结果
    assert '"outcome": "executed"' in llm.seen[2]["content"]
    assert ex.arb.state["hvac.air_mode"] == "fresh"
    assert traces[-1]["type"] == "final"


def test_preference_guardrail_forces_recommend():
    ex = FakeExecutor()
    llm = ScriptedLLM([
        ([("request_action", {"device": "media", "action": "playlist", "value": "light"})], ""),
        ([("recommend", {"actions": [{"device": "media", "action": "playlist", "value": "light"}],
                         "reason": "放松一下"})], ""),
        ([], "给您推荐了轻音乐。"),
    ])
    r = A.run("今天好累", ex, llm=llm)
    obs = [e["observation"] for e in r["trace"] if e["type"] == "observation"]
    assert obs[0]["outcome"] == "needs_confirmation"
    assert obs[1]["outcome"] == "recommended" and ex.arb.state["media.playlist"] == "off"


def test_explicit_preference_is_allowed_and_invalid_args_rejected():
    ex = FakeExecutor()
    llm = ScriptedLLM([
        ([("request_action", {"device": "hvac", "action": "set_temp_passenger", "value": 22}),
          ("request_action", {"device": "hvac", "action": "set_temp", "value": "hot"}),
          ("request_action", {"device": "door", "action": "open", "value": True})], ""),
        ([], "好的"),
    ])
    r = A.run("把空调调到22度", ex, seat="front_passenger", llm=llm)
    obs = [e["observation"] for e in r["trace"] if e["type"] == "observation"]
    assert obs[0]["outcome"] == "executed" and ex.arb.state["hvac.set_temp_passenger"] == 22
    assert obs[1]["outcome"] == "invalid" and obs[2]["outcome"] == "invalid"


def test_max_rounds_and_cancel():
    ex = FakeExecutor()
    llm = ScriptedLLM([([("get_cabin_state", {})], "")] * 10)
    r = A.run("随便看看", ex, llm=llm, max_rounds=4)
    assert r["rounds"] == 4 and any(e["type"] == "max_rounds" for e in r["trace"])
    cancel = threading.Event()
    cancel.set()
    r = A.run("随便看看", ex, llm=ScriptedLLM([]), cancel=cancel)
    assert r["reply"] == "已取消。"


def test_local_rules_explicit_multi_clause():
    ex = FakeExecutor()
    r = A.run("把空调调到22度再开外循环", ex, seat="front_passenger")
    assert r["source"] == "local"
    tools = [e["tool"] for e in r["trace"] if e["type"] == "tool_call"]
    assert tools == ["get_cabin_state", "request_action", "request_action"]
    assert ex.arb.state["hvac.set_temp_passenger"] == 22 and ex.arb.state["hvac.air_mode"] == "fresh"
    assert "副驾温区调到 22" in r["reply"] and "外循环" in r["reply"]


def test_local_rules_vague_request_recommends_preferences():
    ex = FakeExecutor()
    r = A.run("有点闷，想安静一会儿", ex)
    assert ex.arb.state["hvac.air_mode"] == "fresh"           # 非偏好设置直接执行
    assert ex.recs and ex.recs[0][0]["device"] == "media"     # 音量走推荐卡片
    assert "推荐卡片" in r["reply"]


def test_cloud_error_falls_back_to_local():
    class Broken:
        source, model = "cloud", "broken"

        def step(self, messages):
            raise TimeoutError("timeout")
    ex = FakeExecutor()
    r = A.run("把灯打开", ex, llm=Broken())
    assert r["source"] == "local" and any(e["type"] == "fallback" for e in r["trace"])
    assert ex.arb.state["cabin_light.brightness"] == 70


def test_tools_schema_lists_all_devices():
    names = [t["function"]["name"] for t in A.TOOLS]
    assert names == ["get_cabin_state", "request_action", "recommend"]
    assert set(A.TOOLS[1]["function"]["parameters"]["properties"]["device"]["enum"]) == set(P.DEVICES)
