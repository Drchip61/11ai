#!/bin/zsh

# 定义一个函数用于杀掉同名的 screen 会话
kill_screen_if_exists() {
    screen_name=$1
    screen -ls | grep "$screen_name" > /dev/null
    if [ $? -eq 0 ]; then
        echo "Killing existing screen session: $screen_name"
        screen -S "$screen_name" -X quit
    fi
}

# 等待服务端口就绪
wait_for_port() {
    local port=$1
    local name=$2
    local timeout=${3:-120}
    local elapsed=0
    echo "Waiting for $name (port $port) to be ready..."
    while ! ss -tlnp 2>/dev/null | grep -q ":$port "; do
        sleep 2
        elapsed=$((elapsed + 2))
        if [ $elapsed -ge $timeout ]; then
            echo "WARNING: $name (port $port) not ready after ${timeout}s, continuing anyway"
            return 1
        fi
    done
    echo "$name (port $port) is ready (${elapsed}s)"
    return 0
}

# 获取当前脚本所在的目录
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# 检查并杀掉已有的 screen 会话
kill_screen_if_exists "yyassistant"
kill_screen_if_exists "webrtc"
kill_screen_if_exists "asr"
kill_screen_if_exists "tts"
kill_screen_if_exists "database"
kill_screen_if_exists "llm"

echo "Starting services sequentially..."

# 1. ASR (SenseVoice) - port 5052
echo "[1/6] Starting ASR..."
screen -dmS asr zsh -c "source ~/.zshrc; cd ../SenseVoice && conda activate sensevoice && python custom_sensevoice.py; exec zsh"
wait_for_port 5052 "ASR"

# 2. TTS (BertVITS2) - port 9880
echo "[2/6] Starting TTS..."
screen -dmS tts zsh -c "source ~/.zshrc; cd ../Bert-VITS2 && conda activate bertvits && python custom_bertvits.py; exec zsh"
wait_for_port 9880 "TTS" 240

# 3. VectorDatabase - port 5054
echo "[3/6] Starting VectorDatabase..."
screen -dmS database zsh -c "source ~/.zshrc; cd Modules_standalone/VectorDatabase && conda activate database && python database_server.py; exec zsh"
wait_for_port 5054 "VectorDatabase"

# 4. LLM (vLLM) - port 5051
echo "[4/6] Starting LLM..."
screen -dmS llm zsh -c "source ~/.zshrc; cd Modules_standalone/VLLM && conda activate vllm && vllm serve Qwen/Qwen3-8B-AWQ --config config_qwen.yaml; exec zsh"
wait_for_port 5051 "LLM" 180

# 5. Main server (YYAssistant) - port 8000
echo "[5/6] Starting YYAssistant server..."
screen -dmS yyassistant zsh -c "source ~/.zshrc; conda activate yyassistant && uvicorn server_fastapi:app --reload --host 0.0.0.0 --port 8000; exec zsh"
wait_for_port 8000 "YYAssistant"

# 6. WebRTC server - port 18082
echo "[6/6] Starting WebRTC server..."
screen -dmS webrtc zsh -c "source ~/.zshrc; conda activate yyassistant && python server_webrtc.py --port 18082; exec zsh"
wait_for_port 18082 "WebRTC"

echo "All services started successfully."
