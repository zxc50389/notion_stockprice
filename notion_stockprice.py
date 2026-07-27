import requests
from notion_client import Client
from datetime import datetime
import os
import logging
import time

def lambda_handler(event, context):
    logging.basicConfig(level=logging.DEBUG, force=True)
    logger = logging.getLogger(__name__)

    REQUIRED_ENV_VARS = ["BOT_TOKEN", "CHAT_ID", "API_KEY", "NOTION_API_TOKEN", "DATABASE_ID"]
    missing_vars = [var for var in REQUIRED_ENV_VARS if not os.getenv(var)]
    if missing_vars:
        raise EnvironmentError(f"Missing required environment variables: {', '.join(missing_vars)}")

    BOT_TOKEN = os.getenv("BOT_TOKEN")
    CHAT_ID = os.getenv("CHAT_ID")
    TELEGRAM_API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    API_KEY = os.getenv("API_KEY")  # Twelve Data API Key
    NOTION_API_TOKEN = os.getenv("NOTION_API_TOKEN")
    DATABASE_ID = os.getenv("DATABASE_ID")
    EXCLUDE_KEYWORDS = [k.strip() for k in os.getenv("EXCLUDE_KEYWORDS", "").split(",") if k.strip()]

    notion = None
    api_call_count = 0  # Track the number of API calls
    api_call_start_time = time.time()  # Record the start time

    def get_notion_client():
        nonlocal notion
        if notion is None:
            notion = Client(auth=NOTION_API_TOKEN)
        return notion

    def send_telegram_message(message):
        payload = {"chat_id": CHAT_ID, "text": message}
        try:
            response = requests.post(TELEGRAM_API_URL, data=payload)
            response.raise_for_status()
            logger.info(f"Telegram notification sent successfully: {message}")
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to send Telegram notification: {e}")

    def check_rate_limit():
        """Check and handle the API rate limit"""
        nonlocal api_call_count, api_call_start_time
        current_time = time.time()

        # If a minute has passed, reset the counter
        if current_time - api_call_start_time >= 60:
            api_call_count = 0
            api_call_start_time = current_time
            logger.info("API rate limit counter has been reset")

        # If the limit is reached, wait until the next minute
        if api_call_count >= 7:  # Be conservative: use 7 instead of 8
            wait_time = 61 - (current_time - api_call_start_time)
            if wait_time > 0:
                logger.info(f"API rate limit reached, waiting {wait_time:.1f} seconds...")
                time.sleep(wait_time)
                api_call_count = 0
                api_call_start_time = time.time()

    def get_stock_symbols():
        stocks = []
        try:
            notion_client = get_notion_client()
            has_more = True
            start_cursor = None

            while has_more:
                response = notion_client.databases.query(
                    database_id=DATABASE_ID,
                    start_cursor=start_cursor
                )
                for page in response["results"]:
                    properties = page["properties"]
                    if "Stock" in properties and properties["Stock"]["type"] == "title":
                        stock_title = properties["Stock"]["title"]
                        if stock_title:
                            stock_symbol = stock_title[0]["text"]["content"]
                            if any(keyword in stock_symbol for keyword in EXCLUDE_KEYWORDS):
                                logger.info(f"Skipping {stock_symbol} because its name contains an excluded keyword.")
                                continue
                            stocks.append({"id": page["id"], "symbol": stock_symbol})
                has_more = response.get("has_more", False)
                start_cursor = response.get("next_cursor")
        except Exception as e:
            logger.error(f"Error while fetching stock symbols: {e}")
        logger.debug(f"Fetched stock data: {stocks}")
        return stocks

    def get_single_stock_price(symbol, retry_count=0):
        """Fetch the price of a single stock, with retry mechanism"""
        nonlocal api_call_count

        if retry_count >= 3:
            logger.error(f"Still unable to fetch the price for {symbol} after 3 retries")
            return None

        check_rate_limit()

        url = "https://api.twelvedata.com/time_series"
        params = {
            "symbol": symbol,
            "interval": "1day",
            "outputsize": 2,
            "apikey": API_KEY
        }

        logger.debug(f"Calling Twelve Data API to query a single stock: {symbol}")
        try:
            resp = requests.get(url, params=params)
            api_call_count += 1
            logger.info(f"API call count: {api_call_count} (querying {symbol})")

            resp.raise_for_status()
            data = resp.json()
            logger.debug(f"{symbol} API response: {data}")

            # Check for various error conditions
            if "message" in data:
                if "rate limit" in data["message"].lower():
                    logger.warning(f"Received rate limit error ({symbol}), waiting before retrying...")
                    time.sleep(65)
                    api_call_count = 0
                    api_call_start_time = time.time()
                    return get_single_stock_price(symbol, retry_count + 1)
                elif "invalid" in data["message"].lower() or "not found" in data["message"].lower():
                    logger.error(f"{symbol}: {data['message']}")
                    return None
                else:
                    logger.warning(f"{symbol} API warning: {data['message']}")

            if "values" in data and data["values"] and len(data["values"]) > 0:
                price = float(data["values"][0]["close"])
                logger.info(f"Successfully fetched price for {symbol}: {price}")
                return price
            else:
                logger.error(f"{symbol}: No price data found")
                return None

        except requests.exceptions.RequestException as e:
            logger.error(f"Network error - {symbol}: {e}")
            if retry_count < 2:
                time.sleep(5)
                return get_single_stock_price(symbol, retry_count + 1)
            return None
        except Exception as e:
            logger.error(f"Error while fetching price for {symbol}: {e}")
            return None

    def update_stock_price(page_id, price, stock_symbol):
        if price is not None:
            try:
                notion_client = get_notion_client()
                response = notion_client.pages.update(
                    page_id=page_id,
                    properties={"Price": {"number": price}}
                )
                logger.info(f"Updated price of Page {page_id} ({stock_symbol}) to {price}")
            except Exception as e:
                logger.error(f"Error while updating Page {page_id} ({stock_symbol}): {e}")
        else:
            logger.info(f"Skipping update of Page {page_id} ({stock_symbol}) because no valid price was fetched.")

    stocks = get_stock_symbols()
    if not stocks:
        logger.info("No stock symbols found in the database.")
        return {"statusCode": 200, "body": "No stock symbols found"}

    all_results = []  # Collect all stocks and their prices

    # Process each stock one by one to provide more detailed diagnostics
    total_stocks = len(stocks)
    logger.info(f"Starting to process {total_stocks} stocks one by one...")

    for i, stock in enumerate(stocks, 1):
        logger.info(f"=== Processing stock {i}/{total_stocks}: {stock['symbol']} ===")

        price = get_single_stock_price(stock['symbol'])
        update_stock_price(stock["id"], price, stock["symbol"])

        if price is not None:
            all_results.append((stock["symbol"], price))
        else:
            all_results.append((stock["symbol"], None))

        # Take a short break after each stock to avoid querying too frequently
        if i < total_stocks:
            logger.info(f"Resting 2 seconds before continuing...")
            time.sleep(2)

    # Sort by stock symbol
    all_results.sort(key=lambda x: x[0])

    # Build the message, including an analysis of failures
    result_lines = []
    valid_prices = 0
    failed_stocks = []

    for symbol, price in all_results:
        if price is not None:
            result_lines.append(f"✅ {symbol}: ${price:.2f}")
            valid_prices += 1
        else:
            result_lines.append(f"❌ {symbol}: Unable to fetch price")
            failed_stocks.append(symbol)

    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Suggest checking the failed stock symbols
    suggestion = ""
    if failed_stocks:
        suggestion = f"\n\n💡 Possible reasons:\n• Incorrect stock symbol\n• Market closed\n• Insufficient API permissions\n" \
                    f"Failed stocks: {', '.join(failed_stocks[:5])}"
        if len(failed_stocks) > 5:
            suggestion += f" and {len(failed_stocks)} more"

    message = f"📊 Stock price update complete!\n" \
              f"✅ Successfully updated: {valid_prices}/{len(all_results)}\n" \
              f"❌ Failed: {len(failed_stocks)}\n\n" \
              + "\n".join(result_lines) \
              + suggestion \
              + f"\n\n⏰ Update time: {current_time}"
    send_telegram_message(message)

    return {"statusCode": 200, "body": f"Stock price update complete, {valid_prices}/{len(all_results)} succeeded"}
