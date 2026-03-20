import torch
from funasr import AutoModel
# from funasr.utils.postprocess_utils import rich_transcription_postprocess

from flask import Flask, request, jsonify
import json
import time
import os
import re

app = Flask(__name__)

model_dir = "iic/SenseVoiceSmall"
device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Using device: {device}")
model = AutoModel(
    model=model_dir,
    vad_model="fsmn-vad",
    vad_kwargs={"max_single_segment_time": 30000},
    trust_remote_code=True,
    device=device,
    disable_update=True,
)

LANGUAGES = ["<|zh|>", "<|en|>", "<|yue|>", "<|ja|>", "<|ko|>"]

from collections import Counter


def find_most_common_substring(s, substrings):
    # 统计字符串中每个子串的出现次数
    counts = Counter({substring: s.count(substring) for substring in substrings})

    # 找到出现次数最多的子串及其次数
    max_count = max(counts.values())
    most_common = [
        substring for substring in substrings if counts[substring] == max_count
    ]

    # 按照列表中的顺序返回第一个
    return most_common[0], max_count


@app.route("/asr", methods=["POST"])
def sense_voice_custom():
    start = time.time()
    if "file" in request.files:
        file = request.files["file"]
        # 你可以在这里保存文件，或者处理文件内容
        time_stamp = time.strftime("%Y%m%d%H%M%S", time.localtime())
        filename = "tmp/received_file_" + time_stamp + ".wav"
        file.save(filename)
        res = model.generate(
            input=(filename),
            cache={},
            language="auto",  # "zn", "en", "yue", "ja", "ko", "nospeech"
            use_itn=False,
            batch_size_s=0,
        )
        text = res[0]["text"]
        lang, _ = find_most_common_substring(text, LANGUAGES)
        # text = rich_transcription_postprocess(res[0]["text"])
        # 去除<|...|>类似的所有标签
        text = re.sub(r"<\|.*?\|>", "", text)
        print(lang + ": ", text)
        print("Time:", time.time() - start)
        return jsonify({"text": text, "lang": lang})
    else:
        return jsonify({"error": "No file part in the request"})


if __name__ == "__main__":
    # 删除tmp文件夹
    if os.path.exists("tmp"):
        os.system("rm -rf tmp")
    os.makedirs("tmp")

    filename = "test_voice.wav"
    res = model.generate(
        input=(filename),
        cache={},
        language="zh",  # "zn", "en", "yue", "ja", "ko", "nospeech"
        use_itn=False,
        batch_size_s=0,
    )
    print(res[0]["text"])

    app.run(debug=False, host="0.0.0.0", port=5052)
