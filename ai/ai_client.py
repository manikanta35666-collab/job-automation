import os
import json

from openai import OpenAI


class AIClient:

    def __init__(self):

        self.provider = os.getenv(
            "AI_PROVIDER", "groq"
        ).lower()

        self.model = os.environ["AI_MODEL"]

        if self.provider == "groq":

            self.client = OpenAI(
                api_key=os.environ["GROQ_API_KEY"],
                base_url="https://api.groq.com/openai/v1",
                timeout=120,
                max_retries=2
            )

        elif self.provider == "openai":

            self.client = OpenAI(
                api_key=os.environ["OPENAI_API_KEY"],
                base_url="https://api.openai.com/v1",
                timeout=120,
                max_retries=2
            )

        else:

            raise ValueError(
                f"Unsupported AI provider: {self.provider}"
            )

    def generate(
        self,
        system_prompt,
        user_prompt,
        json_mode=False
    ):

        params = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
        }

        if json_mode:
            params["response_format"] = {
                "type": "json_object"
            }

        response = self.client.chat.completions.create(
            **params
        )

        choice = response.choices[0]

        if choice.finish_reason != "stop":
            raise ValueError(
                f"Incomplete AI response: "
                f"{choice.finish_reason}"
            )

        content = choice.message.content

        if not content:
            raise ValueError("Empty AI response")

        return {
            "content": content,
            "provider": self.provider,
            "model": self.model,
            "usage": (
                response.usage.model_dump()
                if response.usage else {}
            )
        }

    def generate_json(
        self,
        system_prompt,
        user_prompt
    ):

        result = self.generate(
            system_prompt=system_prompt + (
                "\nReturn only a valid JSON object. "
                "Do not include markdown or commentary."
            ),
            user_prompt=user_prompt,
            json_mode=True
        )

        result["data"] = json.loads(
            result["content"]
        )

        if not isinstance(result["data"], dict):
            raise ValueError("Expected a JSON object")

        return result
