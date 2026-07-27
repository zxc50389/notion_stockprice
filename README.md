# notion_stockprice

An **AWS Lambda** function that reads a list of stock symbols from a Notion
database, fetches the latest daily closing price from the
[Twelve Data](https://twelvedata.com/) API, writes the price back into Notion,
and sends a summary of the run to a Telegram chat.

## How it works

`notion_stockprice.py` exposes a single `lambda_handler(event, context)` entry
point that:

1. Validates the required environment variables.
2. Queries the Notion database (with pagination) and reads the `Stock` title
   property of each page as a stock symbol. Symbols matching any
   `EXCLUDE_KEYWORDS` entry are skipped.
3. For each symbol, calls the Twelve Data `time_series` endpoint
   (`interval=1day`) and takes the most recent `close` price. Includes rate-limit
   handling (Twelve Data's free tier allows 8 requests/minute) and retries.
4. Writes the price back to the `Price` (number) property of the matching Notion
   page.
5. Sends a Telegram message summarizing which symbols succeeded (✅) and which
   failed (❌).

### Notion database requirements

Your Notion database must have:

- A **`Stock`** property of type **Title** — holds the stock symbol (e.g. `AAPL`).
- A **`Price`** property of type **Number** — where the fetched price is written.

The Notion integration (see `NOTION_API_TOKEN`) must be shared with the database.

## Configuration

Configuration is provided through environment variables. Copy `.env.example` to
`.env` for local development, or set them directly in the Lambda console.

| Variable | Description |
|----------|-------------|
| `API_KEY` | Your [Twelve Data](https://twelvedata.com/) API key. Sign up and copy the key from your dashboard. |
| `BOT_TOKEN` | Telegram bot token from [@BotFather](https://t.me/BotFather). |
| `CHAT_ID` | The Telegram chat ID that should receive the notification. |
| `NOTION_API_TOKEN` | Notion integration token — create an integration at [Notion's API docs](https://developers.notion.com/) and share your database with it. |
| `DATABASE_ID` | The ID of your Notion database (the part of the database URL before any `?`). |
| `EXCLUDE_KEYWORDS` | Optional comma-separated list of substrings; any symbol containing one is skipped (e.g. `loan,debt`). Leave empty to process all symbols. |

### Example

```plaintext
API_KEY=ABCDEFG123456789
BOT_TOKEN=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11
CHAT_ID=987654321
NOTION_API_TOKEN=secret_xxxxyyyyzzzz
DATABASE_ID=abc12345def67890
EXCLUDE_KEYWORDS=loan,debt
```

> Keep your keys secret — never commit a real `.env`. It is already listed in
> `.gitignore`.

## Local development

```bash
pip install -r requirements.txt
```

`requirements.txt` includes `python-dotenv`; when testing outside of Lambda you
can load the `.env` file yourself before invoking the handler, e.g.:

```python
from dotenv import load_dotenv
load_dotenv()
from notion_stockprice import lambda_handler
lambda_handler({}, None)
```

## Deployment

Deploy `notion_stockprice.py` (with its dependencies) as an AWS Lambda function
with the handler set to `notion_stockprice.lambda_handler`, and configure the
environment variables above. Trigger it on a schedule (e.g. Amazon EventBridge)
to update prices periodically.
