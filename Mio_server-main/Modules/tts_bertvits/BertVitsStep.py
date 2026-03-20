import requests
from pydub import AudioSegment
from io import BytesIO
import os

from ..tts_base.TTSStep import TTSStep
from utils.settings import get_setting
addr_bertvits = get_setting("tts", "addr_bertvits")


class BertVitsCaller:
    def __init__(self, config, logger):
        # silent 0.01s audio
        self.config = config
        self.logger = logger

        config_name = self.config.get("voice", "default")
        config_path = f"configs/bertvits/{config_name}.yml"
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                config_content = f.read()
        else:
            config_name = "default"
            config_path = "configs/bertvits/default.yml"
            with open(config_path, "r", encoding="utf-8") as f:
                config_content = f.read()

        language = self.config.get("language", "auto")
        speaker = self.config.get("speaker", "")
        self.empty_audio = AudioSegment.silent(duration=10)
        voice_setup = requests.post(
            addr_bertvits + "/change_model",
            json={"config_name": config_name, "config_content": config_content},
        ).text
        self.logger.info(f"voice setup: {voice_setup}")
        self.default_language = language
        self.default_speaker = speaker

    def call(self, prompt, language="auto", speaker=""):
        try:
            if prompt == "":
                audio_data = self.empty_audio
            else:
                if language == "auto":
                    language = self.default_language
                if speaker == "":
                    speaker = self.default_speaker
                audio = requests.post(
                    addr_bertvits + "/tts",
                    json={
                        "text": prompt,
                        "text_language": language,
                        "speaker": speaker,
                    },
                )
                audio_data = []
                for chunk in audio.iter_content(chunk_size=8192):
                    if chunk:
                        audio_data.append(chunk)
                audio_data = (
                    AudioSegment.from_file(BytesIO(b"".join(audio_data)), format="wav")
                    + self.empty_audio
                )

            # 创建 BytesIO 对象作为内存中的文件
            audio_bytes_io = BytesIO()

            # 将音频数据导出为 WAV 格式，并写入 BytesIO 对象
            audio_data.export(audio_bytes_io, format="wav")

            # 获取字节流
            audio_bytes = audio_bytes_io.getvalue()
            return audio_bytes
        except Exception as e:
            self.logger.error(f"failed to call tts: {e}")
            return ""


class BertVitsStep(TTSStep):
    def custom_init(self):
        self.tts_caller = BertVitsCaller(self.config, self.logger)
        self.tts_caller.call("test")
