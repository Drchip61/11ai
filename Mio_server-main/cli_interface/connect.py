#!/usr/bin/env python3
"""
YYAssistant CLI Interface
A command-line interface for interacting with YYAssistant server
"""

import json
import os
import sys
import asyncio
import websockets
import argparse
import base64
import time


class YYAssistantCLI:
    def __init__(self, config_path="cli_config.json"):
        self.config_path = config_path
        self.config = self.load_config()
        self.websocket = None
        self.running = False
        self.current_responses = {}  # Store responses by timestamp
        self.current_display = ""  # Current display text
        self.response_complete_event = None  # Will be initialized in run()
        self.waiting_for_response = False  # Track if we're waiting for a response

    def load_config(self):
        """Load configuration from JSON file"""
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            print(f"❌ Configuration file {self.config_path} not found")
            sys.exit(1)
        except json.JSONDecodeError:
            print(f"❌ Invalid JSON in {self.config_path}")
            sys.exit(1)

    def print_config(self):
        """Print current configuration"""
        print("\n📋 Current Configuration:")
        print(f"  Client ID: {self.config['client_id']}")
        print(f"  Pipeline: {self.config['pipeline']}")
        print(f"  URL: {self.config['url']}")
        print(f"  Mode: {self.config['mode']}")
        print()

    def register_client(self):
        """Register client with the server before connecting WebSocket"""
        try:
            import requests

            register_url = f"{self.config['url']}/register/"
            response = requests.post(
                register_url, json={"client_id": self.config["client_id"]}
            )

            if response.status_code == 200:
                result = response.json()
                if result["status"] in ["registered", "already registered"]:
                    print(f"✅ Client registered: {result['status']}")
                    return True
                else:
                    print(f"❌ Registration failed: {result}")
                    return False
            else:
                print(
                    f"❌ Registration failed with status code: {response.status_code}"
                )
                return False
        except ImportError:
            print("❌ requests library not available, trying with urllib")
            return self.register_client_urllib()
        except Exception as e:
            print(f"❌ Registration failed: {e}")
            return False

    def register_client_urllib(self):
        """Register client using urllib as fallback"""
        try:
            import urllib.request
            import urllib.parse

            register_url = f"{self.config['url']}/register/"
            data = {"client_id": self.config["client_id"]}

            # Encode data as JSON
            json_data = json.dumps(data).encode("utf-8")

            # Create request
            req = urllib.request.Request(
                register_url,
                data=json_data,
                headers={"Content-Type": "application/json"},
            )

            # Send request
            with urllib.request.urlopen(req) as response:
                result = json.loads(response.read().decode("utf-8"))

                if result["status"] in ["registered", "already registered"]:
                    print(f"✅ Client registered: {result['status']}")
                    return True
                else:
                    print(f"❌ Registration failed: {result}")
                    return False

        except Exception as e:
            print(f"❌ Registration failed: {e}")
            return False

    def encode_audio_file(self, file_path):
        """Encode audio file to base64"""
        try:
            if not os.path.exists(file_path):
                print(f"❌ Audio file not found: {file_path}")
                return None

            with open(file_path, "rb") as f:
                audio_data = f.read()
                encoded = base64.b64encode(audio_data).decode("utf-8")
                return encoded
        except Exception as e:
            print(f"❌ Failed to encode audio file: {e}")
            return None

    async def send_message(self, message):
        """Send message through WebSocket"""
        if self.websocket:
            try:
                await self.websocket.send(json.dumps(message))
                return True
            except Exception as e:
                print(f"❌ Failed to send message: {e}")
                return False
        return False

    async def wait_for_response_complete(self, timeout=30):
        """Wait for EoS signal or timeout"""
        try:
            await asyncio.wait_for(self.response_complete_event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            print("⚠️  Response timeout - no EoS received")
            self.waiting_for_response = False
            return False
        except Exception as e:
            print(f"❌ Error waiting for response: {e}")
            self.waiting_for_response = False
            return False

    def update_response_display(self, timestamp, data):
        """Update and display merged response for a given timestamp"""
        if timestamp not in self.current_responses:
            self.current_responses[timestamp] = {"complete": False, "started": False}

        response = self.current_responses[timestamp]

        # Handle different types of messages
        if "signal" in data:
            if data["signal"] == "SoS":
                # Start of stream
                response["started"] = True
                print(f"🤖 Response: ")
                self.current_display = ""
                # Clear the response complete event for new response
                if self.response_complete_event and self.waiting_for_response:
                    self.response_complete_event.clear()
            elif data["signal"] == "EoS":
                # End of stream
                response["complete"] = True
                # Signal that response is complete
                if self.response_complete_event and self.waiting_for_response:
                    self.response_complete_event.set()
                    self.waiting_for_response = False

        else:
            out = {}
            for key in self.config["output"]:
                if key in data:
                    out[key] = data[key]
            print(f"{json.dumps(out, ensure_ascii=False)}")

        # Clean up completed responses
        if response["complete"] and timestamp in self.current_responses:
            del self.current_responses[timestamp]

    async def handle_messages(self):
        """Handle incoming WebSocket messages"""
        try:
            async for message in self.websocket:
                if not self.running:
                    break

                try:
                    data = json.loads(message)
                    timestamp = data.get("timestamp")

                    # Debug: Print received message
                    if self.config.get("debug", False):
                        print(
                            f"\n[DEBUG] Received: {json.dumps(data, ensure_ascii=False)}"
                        )

                    if "error" in data:
                        print(f"\n❌ Error: {data['error']}")
                    else:
                        self.update_response_display(timestamp, data)

                except json.JSONDecodeError:
                    print(f"\n📨 Received: {message}")

        except websockets.exceptions.ConnectionClosed:
            print("\n🔌 Connection closed by server")
            self.running = False
            # If we were waiting for a response, cancel it
            if self.waiting_for_response and self.response_complete_event:
                self.response_complete_event.set()
                self.waiting_for_response = False
        except Exception as e:
            print(f"\n❌ Message handler error: {e}")
            self.running = False
            # If we were waiting for a response, cancel it
            if self.waiting_for_response and self.response_complete_event:
                self.response_complete_event.set()
                self.waiting_for_response = False

    def init_pipeline(self):
        """Initialize pipeline through HTTP API"""
        try:
            import requests

            init_url = f"{self.config['url']}/init_pipeline/{self.config['client_id']}"
            response = requests.post(
                init_url, json={"config": self.config["pipeline"], "force": True}
            )

            if response.status_code == 200:
                result = response.json()
                if result["status"] == "initialized":
                    print(f"✅ Pipeline initialized: {self.config['pipeline']}")
                    return True
                else:
                    print(f"❌ Pipeline initialization failed: {result}")
                    return False
            else:
                print(
                    f"❌ Pipeline initialization failed with status code: {response.status_code}"
                )
                return False
        except ImportError:
            print("❌ requests library not available, trying with urllib")
            return self.init_pipeline_urllib()
        except Exception as e:
            print(f"❌ Pipeline initialization failed: {e}")
            return False

    def init_pipeline_urllib(self):
        """Initialize pipeline using urllib as fallback"""
        try:
            import urllib.request
            import urllib.parse

            init_url = f"{self.config['url']}/init_pipeline/{self.config['client_id']}"
            data = {"config": self.config["pipeline"], "force": True}

            # Encode data as JSON
            json_data = json.dumps(data).encode("utf-8")

            # Create request
            req = urllib.request.Request(
                init_url, data=json_data, headers={"Content-Type": "application/json"}
            )

            # Send request
            with urllib.request.urlopen(req) as response:
                result = json.loads(response.read().decode("utf-8"))

                if result["status"] == "initialized":
                    print(f"✅ Pipeline initialized: {self.config['pipeline']}")
                    return True
                else:
                    print(f"❌ Pipeline initialization failed: {result}")
                    return False

        except Exception as e:
            print(f"❌ Pipeline initialization failed: {e}")
            return False

    async def connect_websocket(self):
        """Connect to WebSocket server"""
        ws_url = (
            self.config["url"].replace("http://", "ws://").replace("https://", "wss://")
        )
        ws_url = f"{ws_url}/ws/{self.config['client_id']}"

        try:
            print(f"🔗 Connecting to: {ws_url}")
            self.websocket = await websockets.connect(ws_url)
            print("✅ WebSocket connected successfully")

            # Reset response state on reconnection
            self.waiting_for_response = False
            if self.response_complete_event:
                self.response_complete_event.clear()

            return True

        except Exception as e:
            print(f"❌ WebSocket connection failed: {e}")
            return False

    async def text_mode(self):
        """Interactive text mode"""
        print("\n💬 Text Mode")
        print("Type your messages (type 'quit' to exit)")
        print("=" * 50)

        while self.running:
            try:
                # Allow some time for message processing
                await asyncio.sleep(0.1)

                # Get user input asynchronously to avoid blocking the event loop
                user_input = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: input("\n👤 You: ").strip()
                )

                if user_input.lower() == "quit":
                    break
                elif not user_input:
                    continue

                # Check if websocket is still connected
                try:
                    if not self.websocket or self.websocket.closed:
                        print("🔄 Reconnecting...")
                        if not await self.connect_websocket():
                            print("❌ Failed to reconnect. Exiting.")
                            break
                except AttributeError:
                    # Fallback check if websocket doesn't have 'closed' attribute
                    if not self.websocket:
                        print("🔄 Reconnecting...")
                        if not await self.connect_websocket():
                            print("❌ Failed to reconnect. Exiting.")
                            break

                message = {"text": user_input}

                # Set up waiting state before sending message
                self.waiting_for_response = True
                if self.response_complete_event:
                    self.response_complete_event.clear()

                success = await self.send_message(message)

                if not success:
                    print("❌ Failed to send message")
                    self.waiting_for_response = False
                    # Try to reconnect
                    print("🔄 Attempting to reconnect...")
                    if await self.connect_websocket():
                        self.waiting_for_response = True
                        if self.response_complete_event:
                            self.response_complete_event.clear()
                        success = await self.send_message(message)
                        if not success:
                            print("❌ Failed to send message after reconnect")
                            self.waiting_for_response = False

                # Wait for complete response (until EoS)
                if success:
                    print("⏳ Waiting for complete response...")
                    await self.wait_for_response_complete()
                else:
                    self.waiting_for_response = False

            except KeyboardInterrupt:
                print("\n👋 Goodbye!")
                break
            except EOFError:
                print("\n👋 Goodbye!")
                break
            except Exception as e:
                print(f"\n❌ Error in text mode: {e}")
                # Try to reconnect
                print("🔄 Attempting to reconnect...")
                if not await self.connect_websocket():
                    print("❌ Failed to reconnect. Exiting.")
                    break

    async def audio_mode(self):
        """Interactive audio mode"""
        print("\n🎵 Audio Mode")
        print("Enter audio file paths (type 'quit' to exit)")
        print("Supported formats: WAV, MP3, etc.")
        print("=" * 50)

        while self.running:
            try:
                # Get user input asynchronously to avoid blocking the event loop
                file_path = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: input("\n🎤 Audio file path: ").strip()
                )

                if file_path.lower() == "quit":
                    break
                elif not file_path:
                    continue

                # Remove quotes if present
                file_path = file_path.strip("\"'")

                # Expand user path
                file_path = os.path.expanduser(file_path)

                print(f"📁 Processing: {file_path}")
                encoded_audio = self.encode_audio_file(file_path)

                if encoded_audio:
                    message = {"audio_file": encoded_audio}

                    # Set up waiting state before sending message
                    self.waiting_for_response = True
                    if self.response_complete_event:
                        self.response_complete_event.clear()

                    success = await self.send_message(message)

                    if success:
                        print("📤 Audio sent successfully")
                        print("⏳ Waiting for complete response...")
                        await self.wait_for_response_complete()
                    else:
                        print("❌ Failed to send audio")
                        self.waiting_for_response = False

            except KeyboardInterrupt:
                print("\n👋 Goodbye!")
                break
            except EOFError:
                print("\n👋 Goodbye!")
                break

    async def run(self):
        """Main run loop"""
        print("🚀 YYAssistant CLI Interface")
        print("=" * 40)

        self.print_config()

        # Register client first
        if not self.register_client():
            print("❌ Failed to register client. Cannot proceed.")
            return

        # Initialize pipeline
        if not self.init_pipeline():
            print("❌ Failed to initialize pipeline. Cannot proceed.")
            return

        # Connect to WebSocket
        if not await self.connect_websocket():
            return

        # Initialize the response complete event
        self.response_complete_event = asyncio.Event()
        self.waiting_for_response = False

        self.running = True

        # Start message handler
        message_task = asyncio.create_task(self.handle_messages())

        try:
            # Run appropriate mode
            if self.config["mode"] == "text":
                await self.text_mode()
            elif self.config["mode"] == "audio":
                await self.audio_mode()
            else:
                print(f"❌ Unknown mode: {self.config['mode']}")

        finally:
            self.running = False
            message_task.cancel()

            if self.websocket:
                await self.websocket.close()
                print("🔌 Connection closed")


def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description="YYAssistant CLI Interface")
    parser.add_argument(
        "--config", "-c", default="cli_config.json", help="Configuration file path"
    )
    parser.add_argument(
        "--mode", "-m", choices=["text", "audio"], help="Override mode from config"
    )

    args = parser.parse_args()

    # Initialize CLI
    cli = YYAssistantCLI(args.config)

    # Override mode if specified
    if args.mode:
        cli.config["mode"] = args.mode

    # Run main interface
    try:
        asyncio.run(cli.run())
    except KeyboardInterrupt:
        print("\n👋 Goodbye!")
    except Exception as e:
        print(f"❌ Fatal error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
