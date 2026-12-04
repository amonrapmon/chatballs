from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("integrations", "0040_merge_upstream_1312")]

    operations = [
        migrations.AlterField(
            model_name="integration",
            name="provider",
            field=models.CharField(
                choices=[
                    ("YANDEX_SPEECHKIT", "Yandex SpeechKit"),
                    ("CHATROUTER", "ChatRouter"),
                    ("OPENAI", "OpenAI"),
                    ("OPENROUTER", "OpenRouter"),
                    ("ANTHROPIC", "Anthropic"),
                    ("GEMINI", "Gemini"),
                    ("GROQ", "Groq"),
                    ("CUSTOM", "Custom (OpenAI-compatible)"),
                    ("DEMO", "Демо-провайдер (без ключа)"),
                    ("MAX", "MAX"),
                    ("TELEGRAM", "Telegram"),
                    ("VK", "ВКонтакте"),
                    ("WEB", "Web-виджет"),
                    ("EMAIL", "Email (IMAP/SMTP)"),
                    ("API_CONNECTOR", "API Connector"),
                    ("GATEWAY", "Gateway"),
                    ("MCP", "MCP-сервер"),
                    ("HTTP", "HTTP-запрос"),
                    ("ADAPTER", "Адаптер сервиса"),
                ],
                max_length=16,
            ),
        ),
    ]
