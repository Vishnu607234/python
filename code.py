import os
import hmac
import hashlib
import time
import logging
import requests
import click

# ==========================================
# 1. LOGGING CONFIGURATION LAYER
# ==========================================
def setup_logging():
    log_dir = "logs"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)

    logger = logging.getLogger("trading_bot")
    logger.setLevel(logging.DEBUG)

    if logger.handlers:
        return logger

    # Production File Logger (Audit Trail)
    file_handler = logging.FileHandler(os.path.join(log_dir, "bot.log"))
    file_handler.setLevel(logging.DEBUG)
    file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s')
    file_handler.setFormatter(file_formatter)

    # Console Logger (Clean Screen UX)
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_formatter = logging.Formatter('%(levelname)s: %(message)s')
    console_handler.setFormatter(console_formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger

logger = setup_logging()

# ==========================================
# 2. VALIDATION LAYER
# ==========================================
def validate_positive_float(ctx, param, value):
    if value is not None and value <= 0:
        raise click.BadParameter("Numerical parameters must be strictly greater than 0.")
    return value

def validate_symbol(ctx, param, value):
    if not value:
        raise click.BadParameter("Trading symbol parameter cannot be blank.")
    upper_val = value.upper()
    if not upper_val.endswith("USDT"):
        raise click.BadParameter("This bot is scaled for USDT-M Futures. Target pair must terminate in 'USDT'.")
    return upper_val

# ==========================================
# 3. BINANCE CRYPTO & CLIENT LAYER
# ==========================================
class BinanceFuturesTestnetClient:
    BASE_URL = "https://testnet.binancefuture.com"

    def __init__(self, api_key: str, api_secret: str):
        if not api_key or not api_secret:
            logger.error("Attempted client initialization with missing credentials.")
            raise ValueError("API credentials (Key and Secret) are explicitly mandatory.")
        self.api_key = api_key
        self.api_secret = api_secret
        self.headers = {
            "X-MBX-APIKEY": self.api_key,
            "Content-Type": "application/x-www-form-urlencoded"
        }

    def _generate_signature(self, query_string: str) -> str:
        return hmac.new(
            self.api_secret.encode('utf-8'),
            query_string.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

    def send_signed_request(self, method: str, endpoint: str, params: dict = None) -> dict:
        if params is None:
            params = {}
        
        # Inject Required Timestamp for Binance Anti-Replay Security
        params['timestamp'] = int(time.time() * 1000)
        
        # Format query string and append the cryptographic signature
        query_string = "&".join([f"{k}={v}" for k, v in params.items()])
        signature = self._generate_signature(query_string)
        payload = f"{query_string}&signature={signature}"
        
        url = f"{self.BASE_URL}{endpoint}"
        logger.debug(f"Dispatching signed {method} request to {url} with payload: {query_string}")
        
        try:
            if method.upper() == "POST":
                response = requests.post(url, headers=self.headers, data=payload, timeout=12)
            elif method.upper() == "GET":
                response = requests.get(f"{url}?{payload}", headers=self.headers, timeout=12)
            else:
                raise ValueError(f"Unsupported HTTP method: {method}")

            res_json = response.json()
            
            if response.status_code != 200:
                logger.error(f"Binance API Error {response.status_code}: {res_json}")
                return {"success": False, "error": res_json.get("msg", "Unknown API internal error.")}
            
            logger.debug(f"Binance Engine response successfully parsed: {res_json}")
            return {"success": True, "data": res_json}

        except requests.exceptions.RequestException as e:
            logger.critical(f"Connection network fault intercepted: {str(e)}")
            return {"success": False, "error": f"Transport layer networking anomaly: {str(e)}"}

# ==========================================
# 4. ORDER MANAGEMENT ENGINE LAYER
# ==========================================
class OrderManager:
    def __init__(self, client: BinanceFuturesTestnetClient):
        self.client = client

    def place_futures_order(self, symbol: str, side: str, order_type: str, quantity: float, price: float = None):
        endpoint = "/fapi/v1/order"
        
        params = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": quantity,
        }

        if order_type.upper() == "LIMIT":
            if price is None:
                logger.error("Order rejected: Limit execution requires a target price.")
                return {"success": False, "error": "Price assignment parameter missing but required for LIMIT orders."}
            params["price"] = price
            params["timeInForce"] = "GTC"  # Good 'Til Cancelled instruction

        logger.info(f"Assembling Order Execution -> {side} {quantity} {symbol} via style {order_type}")
        return self.client.send_signed_request("POST", endpoint, params)

# ==========================================
# 5. COMMAND LINE USER INTERFACE (UX) LAYER
# ==========================================
@click.command()
@click.option('--symbol', required=True, callback=validate_symbol, help='Target trading pair string (e.g., BTCUSDT)')
@click.option('--side', required=True, type=click.Choice(['BUY', 'SELL'], case_sensitive=False), help='Transaction side')
@click.option('--type', 'order_type', required=True, type=click.Choice(['MARKET', 'LIMIT'], case_sensitive=False), help='Order execution strategy')
@click.option('--quantity', required=True, type=float, callback=validate_positive_float, help='Total volume allocation units')
@click.option('--price', type=float, callback=validate_positive_float, help='Target price limit (Mandatory for LIMIT types)')
def run_cli(symbol, side, order_type, quantity, price):
    """
    Binance Futures Testnet Portfolio Automated Order Gateway.
    """
    api_key = os.getenv("BINANCE_TESTNET_API_KEY")
    api_secret = os.getenv("BINANCE_TESTNET_API_SECRET")

    if not api_key or not api_secret:
        click.secho("\n[CRITICAL ERROR] Missing Environment Security Tokens.", fg="red", bold=True)
        click.echo("Please apply variable credentials to your active terminal:")
        click.echo("  export BINANCE_TESTNET_API_KEY='your_key_here'")
        click.echo("  export BINANCE_TESTNET_API_SECRET='your_secret_here'\n")
        return

    # Cross-parameter confirmation logic step
    if order_type.upper() == 'LIMIT' and price is None:
        logger.error("Command rejection: Limit trade profile configuration missing price flag.")
        click.secho("Error Validation Intercept: The '--price' flag must be specified when using LIMIT types.", fg="red", bold=True)
        return

    try:
        client = BinanceFuturesTestnetClient(api_key=api_key, api_secret=api_secret)
        order_manager = OrderManager(client)
        
        click.echo("\n" + "="*45)
        click.secho(" TRANSMISSION ORDER SUMMARY", fg="cyan", bold=True)
        click.echo("="*45)
        click.echo(f"  Ticker Asset Symbol : {symbol}")
        click.echo(f"  Direction Target    : {side.upper()}")
        click.echo(f"  Strategy Protocol   : {order_type.upper()}")
        click.echo(f"  Volume Target Units : {quantity}")
        if price:
            click.echo(f"  Target Price        : {price}")
        click.echo("="*45 + "\n")

        response = order_manager.place_futures_order(
            symbol=symbol, side=side, order_type=order_type, quantity=quantity, price=price
        )

        if response.get("success"):
            data = response["data"]
            click.secho("✔ ENGINE EXECUTION CONFIRMED SUCCESSFUL", fg="green", bold=True)
            click.echo(f"  Assigned Order ID : {data.get('orderId')}")
            click.echo(f"  Lifecycle Status  : {data.get('status')}")
            click.echo(f"  Filled Qty Volume : {data.get('executedQty')}")
            
            avg_price = data.get('avgPrice')
            if not avg_price or float(avg_price) == 0:
                avg_price = data.get('price', 'N/A')
                
            click.echo(f"  Clearing Price    : {avg_price}")
            logger.info(f"Order processed successfully via system engine. System Order ID: {data.get('orderId')}")
        else:
            click.secho("❌ ORDER REQUEST DECLARED INVALID BY EXCHANGE", fg="red", bold=True)
            click.echo(f"  Reason Recieved: {response.get('error')}")
            
    except Exception as e:
        logger.critical(f"Unchecked runtime error: {str(e)}", exc_info=True)
        click.secho(f"Critical tracking thread error raised: {e}", fg="red")

if __name__ == '__main__':
    run_cli()