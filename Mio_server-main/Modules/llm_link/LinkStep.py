import requests

from ..llm_base.LLMStep import BaseLLMCaller, LLMStep
from utils.settings import get_setting
link_api = get_setting("llm", "link_api")


class LinkCaller(BaseLLMCaller):
    def __init__(self, id, config, logger):
        super().__init__(id, config, logger)
        self.clear_history()

    def clear_history(self):
        url = link_api + "/clear_history"
        data = {"id": self.client_id}
        headers = {"Content-Type": "application/json"}
        try:
            requests.post(url, json=data, headers=headers)
        except Exception as e:
            self.logger.error(f"clear_history error: {e}")
            return "error"

    def call_stream(self, prompt):
        url = link_api
        data = {"prompt": prompt, "id": self.client_id}
        headers = {"Content-Type": "application/json"}
        try:
            response = requests.post(url, json=data, headers=headers, stream=True)
            if response.status_code == 200:
                for line in response.iter_lines():
                    if line:
                        decoded_line = line.decode("utf-8")
                        yield decoded_line
            else:
                self.logger.error(f"Error: {response.status_code} - {response.text}")
        except Exception as e:
            self.logger.error(f"call_stream error: {e}")
            return "error"


class LinkStep(LLMStep):
    def custom_init(self):
        self.llm_caller = LinkCaller(self.client_id, self.config, self.logger)
