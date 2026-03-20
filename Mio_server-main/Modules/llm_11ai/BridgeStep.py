import time
import requests

from ..base.BaseProcessingStep import BaseProcessingStep


class Bridge11AICaller:
    def __init__(self, client_id, config, logger):
        self.client_id = client_id
        self.config = config
        self.logger = logger
        self.server_url = self.config.get("server_url", "http://127.0.0.1:3000").rstrip("/")
        self.start_path = self.config.get("start_path", "/v1/mio/bridge/start")
        self.status_path = self.config.get(
            "status_path",
            "/v1/mio/bridge/sessions/{session_id}/turns/{turn_id}",
        )
        self.interrupt_path = self.config.get(
            "interrupt_path",
            "/v1/mio/bridge/interrupt",
        )
        self.request_timeout_s = self.config.get("request_timeout_s", 5)
        self.reply_timeout_s = self.config.get("reply_timeout_s", 60)
        self.poll_interval_s = self.config.get("poll_interval_s", 0.1)
        self.locale = self.config.get("locale", "zh-CN")
        self.timezone = self.config.get("timezone", "Asia/Shanghai")
        self.channel = self.config.get("channel", "bridge")
        self.capabilities = self.config.get("capabilities", {"tts": True})
        self.session = requests.Session()
        self.session_id = self.config.get("session_id")
        self.current_turn_id = None

    def _url(self, path):
        return f"{self.server_url}{path}"

    def start_turn(self, prompt, timestamp=None):
        payload = {
            "user_id": self.client_id,
            "session_id": self.session_id,
            "text": prompt,
            "channel": self.channel,
            "locale": self.locale,
            "timezone": self.timezone,
            "capabilities": self.capabilities,
        }
        if timestamp is not None:
            payload["timestamp"] = timestamp
        response = self.session.post(
            self._url(self.start_path),
            json=payload,
            timeout=self.request_timeout_s,
        )
        response.raise_for_status()
        data = response.json()
        self.session_id = data["session_id"]
        self.current_turn_id = data["turn_id"]
        return data

    def poll_turn(self):
        if not self.session_id or not self.current_turn_id:
            return None
        url = self._url(
            self.status_path.format(
                session_id=self.session_id,
                turn_id=self.current_turn_id,
            )
        )
        response = self.session.get(url, timeout=self.request_timeout_s)
        response.raise_for_status()
        return response.json()

    def interrupt_current(self, reason="server_cancel"):
        if not self.session_id or not self.current_turn_id:
            return
        try:
            response = self.session.post(
                self._url(self.interrupt_path),
                json={
                    "session_id": self.session_id,
                    "turn_id": self.current_turn_id,
                    "reason": reason,
                },
                timeout=self.request_timeout_s,
            )
            response.raise_for_status()
        except Exception as e:
            self.logger.error(f"Failed to interrupt 11ai turn: {e}")

    def wait_for_segment(self, prompt, timestamp, check_cancel):
        self.start_turn(prompt, timestamp)
        deadline = time.time() + self.reply_timeout_s
        while time.time() < deadline:
            if check_cancel():
                self.logger.info("cancel detected while polling 11ai bridge")
                return None
            status = self.poll_turn()
            if status is None:
                time.sleep(self.poll_interval_s)
                continue
            if status.get("segment") is not None:
                return status["segment"]
            if status.get("error") is not None:
                raise RuntimeError(status["error"].get("message", "11ai turn failed"))
            if status.get("status") in {"failed", "interrupted"}:
                raise RuntimeError(f"11ai turn ended with status {status['status']}")
            time.sleep(self.poll_interval_s)
        self.interrupt_current(reason="bridge_timeout")
        raise TimeoutError("Timed out waiting for 11ai bridge reply")

    def close(self):
        self.session.close()


class Bridge11AIStep(BaseProcessingStep):
    def custom_init(self):
        self.bridge = Bridge11AICaller(self.client_id, self.config, self.logger)
        self.emit_signals = self.config.get("emit_signals", False)

    def custom_cancel(self, cancel_message):
        self.bridge.interrupt_current(reason=cancel_message.get("signal", "server_cancel"))

    def custom_dispose(self):
        self.bridge.close()

    def process(self, data, pass_data={}):
        prompt = data.get("prompt", "").strip()
        if prompt == "":
            self.logger.info("empty prompt, skipping bridge call")
            return

        timestamp = data.get("timestamp", pass_data.get("timestamp"))
        timestamp_data = {}
        if timestamp is not None:
            timestamp_data["timestamp"] = timestamp

        if self.emit_signals:
            self.output_to_queue(
                {"signal": "SoS"},
                timestamp_data,
                is_add_destination=False,
                is_add_pass_data=False,
            )

        segment = self.bridge.wait_for_segment(
            prompt,
            timestamp,
            self.check_cancel,
        )
        if segment is None:
            return

        output_data = {}
        for key, value in segment.items():
            self.add_output(output_data, key, value)

        self.output_to_queue(
            output_data,
            timestamp_data,
            is_add_destination=False,
            is_add_pass_data=False,
        )

        if self.emit_signals:
            self.output_to_queue(
                {"signal": "EoS"},
                timestamp_data,
                is_add_destination=False,
                is_add_pass_data=False,
            )
