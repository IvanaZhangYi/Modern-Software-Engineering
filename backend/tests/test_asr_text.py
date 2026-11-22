from cockpit import protocol as P
from cockpit.agents.passenger import parse
from cockpit.edge.server import clean_asr_text


def test_clean_removes_enumeration_commas_and_spaces_but_keeps_final_punctuation():
    assert clean_asr_text("主驾、温度、调到、二十六度。") == "主驾温度调到二十六度。"
    assert clean_asr_text("主架温度 挑刀 二十六度。") == "主架温度挑刀二十六度。"
    assert clean_asr_text("调到 26 度") == "调到26度"
    assert clean_asr_text("有点闷，想安静一会儿") == "有点闷，想安静一会儿"   # 全角逗号是语义停顿，不动
    assert clean_asr_text("turn on AC") == "turn on AC"                      # 英文单词之间的空格不动
    assert clean_asr_text("") == ""


def test_cleaned_prompt_style_output_is_understood_by_the_parser():
    state = dict(P.DEFAULT_DEVICE_STATE)
    broken = "主驾、温度、调到、二十六度。"
    assert parse(broken, state, seat="front_passenger")["actions"] == []           # 清理前解析不出操作
    assert parse(clean_asr_text(broken), state, seat="front_passenger")["actions"] == [("hvac", "set_temp", 26)]
