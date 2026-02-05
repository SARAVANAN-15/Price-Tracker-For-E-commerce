from flask import Flask, render_template, request, redirect, url_for, flash, send_file
import csv
import os
import requests
from bs4 import BeautifulSoup
from twilio.rest import Client
from datetime import datetime
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from io import BytesIO

app = Flask(__name__)
app.secret_key = 'secret123'  # For flash messages

CSV_FILE = 'products.csv'
HISTORY_FILE = 'price_history.csv'

# Twilio Config
TWILIO_SID = 'AC57d6640f8676d484648ec27a31fb0610'
TWILIO_AUTH_TOKEN = '488177ed905e6e2ab7898245c22770d6'
FROM_WA = 'whatsapp:+14155238886'


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/add', methods=['POST'])
def add():
    url = request.form['url']
    target_price = request.form['target_price']
    phone = request.form['phone']

    if not url or not target_price or not phone:
        flash('All fields are required!', 'error')
        return redirect(url_for('index'))

    try:
        float(target_price)
    except ValueError:
        flash('Target price must be a number!', 'error')
        return redirect(url_for('index'))

    with open(CSV_FILE, 'a', newline='') as file:
        writer = csv.writer(file)
        writer.writerow([url, target_price, phone])

    flash('Product added successfully!', 'success')
    return redirect(url_for('index'))


@app.route('/check')
def check_prices():
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
        'Accept-Language': 'en-US,en;q=0.9',
    }

    if not os.path.exists(CSV_FILE):
        flash('No products to check!', 'info')
        return redirect(url_for('index'))

    # If user is coming to /check from the button, show product selection list first
    products = []
    if os.path.exists(CSV_FILE):
        with open(CSV_FILE, 'r') as file:
            reader = csv.reader(file)
            products = list(reader)
    if not products:
        flash('No products to check!', 'info')
        return redirect(url_for('index'))

    return render_template('select_cart_product.html', products=products)


@app.route('/check_item/<int:product_index>')
def check_item(product_index: int):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
        'Accept-Language': 'en-US,en;q=0.9',
    }

    alert_sent = False

    def parse_product_row(row: list[str]):
        # Accept rows with various schemas. Extract url, target_price, phone.
        cleaned = [str(col).strip() for col in row if str(col).strip() != '']
        if len(cleaned) < 3:
            return None
        # URL: first field starting with http
        url = next((c for c in cleaned if c.lower().startswith('http')), None)
        if not url:
            return None
        # Phone: last field that looks like a phone (+ or digits, length >= 10)
        phone_candidates = [c for c in cleaned if c.replace('+', '').replace('-', '').replace(' ', '').isdigit()]
        phone = None
        if phone_candidates:
            for c in reversed(phone_candidates):
                digits_only = c.replace('+', '').replace('-', '').replace(' ', '')
                if len(digits_only) >= 10:
                    phone = c
                    break
        # Target price: choose the last numeric field before phone if possible, else last numeric after URL
        numeric_values = []
        for c in cleaned:
            try:
                numeric_values.append((c, float(c)))
            except ValueError:
                continue
        target_price = None
        if numeric_values:
            # Prefer a numeric value that appears before phone in the row sequence
            if phone and phone in cleaned:
                phone_index = cleaned.index(phone)
                candidates = [(s, v) for (s, v) in numeric_values if cleaned.index(s) < phone_index]
                if candidates:
                    target_price = candidates[-1][1]
            if target_price is None:
                target_price = numeric_values[-1][1]
        if not (url and target_price is not None and phone):
            return None
        return url, float(target_price), phone

    def extract_title_and_price_from_soup(resolved_url: str, soup: BeautifulSoup):
        # Site-specific selectors with generic fallbacks
        from urllib.parse import urlparse
        domain = urlparse(resolved_url).netloc.lower()

        def get_meta_title():
            og = soup.find('meta', attrs={'property': 'og:title'}) or soup.find('meta', attrs={'name': 'og:title'})
            return og.get('content').strip() if og and og.get('content') else None

        def get_first_rupee_price():
            import re
            text_nodes = soup.find_all(text=True)
            for t in text_nodes:
                if '₹' in t:
                    match = re.search(r'₹\s*([0-9][0-9,]*\.?[0-9]*)', t)
                    if match:
                        try:
                            return float(match.group(1).replace(',', ''))
                        except ValueError:
                            continue
            return None

        title = None
        price_value = None

        if 'amazon.' in domain:
            title_tag = soup.find(id='productTitle')
            price_tag = soup.find("span", class_="a-offscreen") or soup.select_one('span.a-price span.a-offscreen')
            if title_tag:
                title = title_tag.get_text(strip=True)
            if price_tag:
                price_value = float(price_tag.get_text(strip=True).replace('₹', '').replace(',', ''))

        elif 'flipkart.' in domain:
            # Titles: prefer meta tags from the provided HTML, then visible headings
            tw = soup.find('meta', attrs={'name': 'twitter:title'})
            ogt = soup.find('meta', attrs={'property': 'og:title'})
            title_tag = soup.select_one('span.B_NuCI') or soup.select_one('h1.YiMKTQ')
            if tw and tw.get('content'):
                title = tw.get('content').strip()
            elif ogt and ogt.get('content'):
                title = ogt.get('content').strip()
            elif title_tag:
                title = title_tag.get_text(strip=True)

            # Prices (several fallbacks)
            # 1) Known/current class patterns observed on Flipkart
            def parse_price_text(txt: str):
                import re
                m = re.search(r'([0-9][0-9,]*\.?[0-9]*)', txt)
                return float(m.group(1).replace(',', '')) if m else None

            if price_value is None:
                selectors = [
                    'div._30jeq3._16Jk6d',
                    'div._30jeq3',
                    'div._16Jk6d',
                    'div.Nx9bqj',
                    'div.CxhGGd',
                    'div.CxhGGd.Nx9bqj',
                    'div[class*="Nx9bqj"]',
                    'div[class*="_25b18"]',
                    'div[class*="aMaAEs"] span[class*="dyC4hf"]',
                ]
                for sel in selectors:
                    el = soup.select_one(sel)
                    if el:
                        try:
                            price_value = parse_price_text(el.get_text(strip=True))
                            if price_value is not None:
                                break
                        except Exception:
                            pass
            # 2) Meta tags
            if price_value is None:
                meta_price = soup.find('meta', attrs={'itemprop': 'price'}) or soup.find('meta', attrs={'property': 'product:price:amount'})
                if meta_price and meta_price.get('content'):
                    try:
                        price_value = float(meta_price.get('content').strip().replace(',', ''))
                    except ValueError:
                        price_value = None
            # 3) JSON-LD structured data
            if price_value is None:
                import json
                for script in soup.find_all('script', type='application/ld+json'):
                    try:
                        data = json.loads(script.string or '')
                    except Exception:
                        continue
                    candidates = data if isinstance(data, list) else [data]
                    for obj in candidates:
                        offers = obj.get('offers') if isinstance(obj, dict) else None
                        if isinstance(offers, dict):
                            price_str = offers.get('price') or offers.get('lowPrice') or offers.get('highPrice')
                            if price_str:
                                try:
                                    price_value = float(str(price_str).replace(',', ''))
                                    break
                                except ValueError:
                                    pass
                        price_str = obj.get('price') if isinstance(obj, dict) else None
                        if price_str:
                            try:
                                price_value = float(str(price_str).replace(',', ''))
                                break
                            except ValueError:
                                pass
                    if price_value is not None:
                        break

        elif 'meesho.' in domain:
            # Meesho listing/detail selectors based on provided markup
            # Title: prefer specific product title span, then <h1>, then meta
            title_span = soup.select_one('span.NewProductCardstyled__ProductTitle-sc-6y2tys-4.cmaGzD')
            if title_span:
                title = title_span.get_text(strip=True)
            else:
                title_tag = soup.find('h1')
                if title_tag:
                    title = title_tag.get_text(strip=True)
            if not title:
                tw = soup.find('meta', attrs={'name': 'twitter:title'})
                if tw and tw.get('content'):
                    title = tw.get('content').strip()

            # Price: prioritize the main selling price inside the price row
            price_row = soup.select_one('div.NewProductCardstyled__PriceRow-sc-6y2tys-7')
            if price_row and price_value is None:
                # Try common primary price elements within the row
                candidates = [
                    'h5.sc-eDvSVe.dwCrSh',
                    'span.gKTlAp',
                    '[data-testid="selling-price"]',
                ]
                for sel in candidates:
                    el = price_row.select_one(sel)
                    if el:
                        try:
                            price_value = float(el.get_text(strip=True).replace('₹', '').replace(',', ''))
                            break
                        except ValueError:
                            price_value = None
            # JSON-LD offers fallback on Meesho
            if price_value is None:
                import json
                for script in soup.find_all('script', type='application/ld+json'):
                    try:
                        data = json.loads(script.string or '')
                    except Exception:
                        continue
                    objs = data if isinstance(data, list) else [data]
                    for obj in objs:
                        offers = obj.get('offers') if isinstance(obj, dict) else None
                        if isinstance(offers, dict):
                            price_str = offers.get('price') or offers.get('lowPrice') or offers.get('highPrice')
                            if price_str:
                                try:
                                    price_value = float(str(price_str).replace(',', ''))
                                    break
                                except ValueError:
                                    pass
                    if price_value is not None:
                        break
            # Fallback handled below via get_first_rupee_price

        # Fallbacks
        if not title:
            title = get_meta_title()
        if price_value is None:
            if 'meesho.' in domain and price_value is None:
                # Constrained scan within price row to avoid picking offer prices
                price_row = soup.select_one('div.NewProductCardstyled__PriceRow-sc-6y2tys-7')
                if price_row:
                    import re
                    texts = price_row.get_text(" ", strip=True)
                    m = re.search(r'₹\s*([0-9][0-9,]*\.?[0-9]*)', texts)
                    if m:
                        try:
                            price_value = float(m.group(1).replace(',', ''))
                        except ValueError:
                            price_value = None
            if price_value is None:
                price_value = get_first_rupee_price()

        return title, price_value

    # Fetch the specific product row
    if not os.path.exists(CSV_FILE):
        flash('No products to check!', 'info')
        return redirect(url_for('index'))
    with open(CSV_FILE, 'r') as file:
        products = list(csv.reader(file))

    if product_index < 0 or product_index >= len(products):
        flash('Invalid product selection.', 'error')
        return redirect(url_for('check_prices'))

    parsed = parse_product_row(products[product_index])
    if not parsed:
        flash('Could not parse the selected product row.', 'error')
        return redirect(url_for('check_prices'))

    url, target_price, phone = parsed
    try:
        target_price = float(target_price)
        resolved_url = requests.head(url, headers=headers, allow_redirects=True).url
        page = requests.get(resolved_url, headers=headers, timeout=15)
        soup = BeautifulSoup(page.content, 'html.parser')

        # Reuse the same extractor used in the bulk flow
        def extract_title_and_price_from_soup(resolved_url: str, soup: BeautifulSoup):
            from urllib.parse import urlparse
            domain = urlparse(resolved_url).netloc.lower()
            def get_meta_title():
                og = soup.find('meta', attrs={'property': 'og:title'}) or soup.find('meta', attrs={'name': 'og:title'})
                return og.get('content').strip() if og and og.get('content') else None
            def get_first_rupee_price():
                import re
                text_nodes = soup.find_all(text=True)
                for t in text_nodes:
                    if '₹' in t:
                        match = re.search(r'₹\s*([0-9][0-9,]*\.?[0-9]*)', t)
                        if match:
                            try:
                                return float(match.group(1).replace(',', ''))
                            except ValueError:
                                continue
                return None
            title_local = None
            price_value_local = None
            if 'amazon.' in domain:
                title_tag = soup.find(id='productTitle')
                price_tag = soup.find("span", class_="a-offscreen") or soup.select_one('span.a-price span.a-offscreen')
                if title_tag:
                    title_local = title_tag.get_text(strip=True)
                if price_tag:
                    price_value_local = float(price_tag.get_text(strip=True).replace('₹', '').replace(',', ''))
            elif 'flipkart.' in domain:
                # Prefer meta tags then visible headings
                tw = soup.find('meta', attrs={'name': 'twitter:title'})
                ogt = soup.find('meta', attrs={'property': 'og:title'})
                title_tag = soup.select_one('span.B_NuCI')
                if tw and tw.get('content'):
                    title_local = tw.get('content').strip()
                elif ogt and ogt.get('content'):
                    title_local = ogt.get('content').strip()
                elif title_tag:
                    title_local = title_tag.get_text(strip=True)

                # Robust price detection
                def parse_price_text_local(txt: str):
                    import re
                    m = re.search(r'([0-9][0-9,]*\.?[0-9]*)', txt)
                    return float(m.group(1).replace(',', '')) if m else None

                selectors = [
                    'div._30jeq3._16Jk6d',
                    'div._30jeq3',
                    'div._16Jk6d',
                    'div.Nx9bqj',
                    'div.CxhGGd',
                    'div.CxhGGd.Nx9bqj',
                    'div[class*="Nx9bqj"]',
                    'div[class*="_25b18"]',
                    'div[class*="aMaAEs"] span[class*="dyC4hf"]',
                ]
                for sel in selectors:
                    el = soup.select_one(sel)
                    if el:
                        try:
                            price_value_local = parse_price_text_local(el.get_text(strip=True))
                            if price_value_local is not None:
                                break
                        except Exception:
                            pass
            elif 'meesho.' in domain:
                # Title
                title_span = soup.select_one('span.NewProductCardstyled__ProductTitle-sc-6y2tys-4.cmaGzD')
                if title_span:
                    title_local = title_span.get_text(strip=True)
                else:
                    title_tag = soup.find('h1')
                    if title_tag:
                        title_local = title_tag.get_text(strip=True)
                if not title_local:
                    tw = soup.find('meta', attrs={'name': 'twitter:title'})
                    if tw and tw.get('content'):
                        title_local = tw.get('content').strip()

                # Price
                price_el = soup.select_one('span.gKTlAp')
                if price_el:
                    try:
                        price_value_local = float(price_el.get_text(strip=True).replace('₹', '').replace(',', ''))
                    except ValueError:
                        price_value_local = None
            if not title_local:
                title_local = get_meta_title()
            if price_value_local is None:
                if 'meesho.' in domain:
                    price_row = soup.select_one('div.NewProductCardstyled__PriceRow-sc-6y2tys-7')
                    if price_row:
                        import re
                        texts = price_row.get_text(" ", strip=True)
                        m = re.search(r'₹\s*([0-9][0-9,]*\.?[0-9]*)', texts)
                        if m:
                            try:
                                price_value_local = float(m.group(1).replace(',', ''))
                            except ValueError:
                                price_value_local = None
                if price_value_local is None:
                    price_value_local = get_first_rupee_price()
            return title_local, price_value_local

        title, current_price = extract_title_and_price_from_soup(resolved_url, soup)

        # Write to history (optional but consistent with bulk)
        if title and current_price is not None:
            with open(HISTORY_FILE, 'a', newline='') as hist_file:
                hist_writer = csv.writer(hist_file)
                hist_writer.writerow([title, datetime.now().strftime("%Y-%m-%d %H:%M"), current_price])

        # Determine status vs target
        below_or_equal = (current_price is not None and current_price <= target_price)
        return render_template('current_price.html',
                               title=title or 'Unknown Product',
                               current_price=current_price,
                               target_price=target_price,
                               product_url=resolved_url,
                               status='Good! At/Below Target' if below_or_equal else 'Above Target')

    except Exception as e:
        print(f"Error: {e}")
        flash('Failed to fetch the selected product price.', 'error')
        return redirect(url_for('check_prices'))


def send_whatsapp_alert(product, price, link, to_number):
    client = Client(TWILIO_SID, TWILIO_AUTH_TOKEN)
    body = f'🛒 Price Alert!\n\n"{product}" is now ₹{price}!\nCheck it here:\n{link}'
    try:
        client.messages.create(
            body=body,
            from_=FROM_WA,
            to=f'whatsapp:{to_number}'
        )
        print(f"✅ Alert sent to {to_number}")
    except Exception as e:
        print(f"❌ WhatsApp alert failed: {e}")


## Removed Meesho manual route as per user request

@app.route('/history_chart')
def history_chart():
    if not os.path.exists(HISTORY_FILE):
        flash("No price history found!", "info")
        return redirect(url_for('index'))

    titles = []
    timestamps = []
    prices = []

    def parse_history_row(row: list[str]):
        # Accept rows like [title, timestamp, price] or [title, url, timestamp, price]
        # Strategy: price is last numeric; timestamp is a parsable datetime before it; title is first field
        if not row:
            return None
        title = row[0]
        # Find price (last numeric float)
        price_value = None
        price_index = None
        for idx in range(len(row) - 1, -1, -1):
            try:
                price_value = float(str(row[idx]).strip().replace('₹', '').replace(',', ''))
                price_index = idx
                break
            except ValueError:
                continue
        if price_index is None:
            return None
        # Find timestamp before price
        ts_value = None
        for idx in range(price_index - 1, -1, -1):
            candidate = str(row[idx]).strip()
            try:
                ts_value = datetime.strptime(candidate, "%Y-%m-%d %H:%M")
                break
            except ValueError:
                continue
        if ts_value is None:
            return None
        return title, ts_value, float(price_value)

    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            parsed = parse_history_row(row)
            if not parsed:
                continue
            title, ts, price = parsed
            titles.append(title)
            timestamps.append(ts)
            prices.append(price)

    plt.figure(figsize=(10, 5))
    plt.plot(timestamps, prices, marker='o', linestyle='-', color='blue')
    plt.title(f"Price Trend: {titles[-1] if titles else 'No Title'}")
    plt.xlabel("Time")
    plt.ylabel("Price (INR)")
    plt.grid(True)
    plt.tight_layout()

    img = BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return send_file(img, mimetype='image/png')


# Serve per-product history chart image
@app.route('/history_chart/product/<int:title_index>')
def history_chart_for_title(title_index: int):
    if not os.path.exists(HISTORY_FILE):
        flash("No price history found!", "info")
        return redirect(url_for('index'))

    # Build list of unique titles
    unique_titles = []
    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            if row and row[0] not in unique_titles:
                unique_titles.append(row[0])

    if title_index < 0 or title_index >= len(unique_titles):
        flash('Invalid product selection.', 'error')
        return redirect(url_for('all_products_chart'))

    selected_title = unique_titles[title_index]

    # Gather data points for the selected title using robust parsing
    def parse_history_row(row: list[str]):
        if not row:
            return None
        row_title = row[0]
        # price is last numeric
        price_value = None
        price_index = None
        for idx in range(len(row) - 1, -1, -1):
            try:
                price_value = float(str(row[idx]).strip().replace('₹', '').replace(',', ''))
                price_index = idx
                break
            except ValueError:
                continue
        if price_index is None:
            return None
        ts_value = None
        for idx in range(price_index - 1, -1, -1):
            candidate = str(row[idx]).strip()
            try:
                ts_value = datetime.strptime(candidate, "%Y-%m-%d %H:%M")
                break
            except ValueError:
                continue
        if ts_value is None:
            return None
        return row_title, ts_value, float(price_value)

    timestamps = []
    prices = []
    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            parsed = parse_history_row(row)
            if not parsed:
                continue
            row_title, ts, price = parsed
            if row_title == selected_title:
                timestamps.append(ts)
                prices.append(price)

    if not timestamps:
        flash('No history data for the selected product yet.', 'info')
        return redirect(url_for('all_products_chart'))

    plt.figure(figsize=(10, 5))
    plt.plot(timestamps, prices, marker='o', linestyle='-', color='blue')
    plt.title(f"Price Trend: {selected_title}")
    plt.xlabel("Time")
    plt.ylabel("Price (INR)")
    plt.grid(True)
    plt.tight_layout()

    img = BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return send_file(img, mimetype='image/png')


# Page that shows per-product chart using the image endpoint above
@app.route('/product_history_chart/<int:title_index>')
def product_history_chart(title_index: int):
    chart_path = url_for('history_chart_for_title', title_index=title_index).lstrip('/')
    # Resolve selected title for heading
    unique_titles = []
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, 'r') as file:
            reader = csv.reader(file)
            for row in reader:
                if row and row[0] not in unique_titles:
                    unique_titles.append(row[0])
    product_name = unique_titles[title_index] if 0 <= title_index < len(unique_titles) else f'Product #{title_index + 1}'
    return render_template('chart.html', product=product_name, chart_url=chart_path)


# Title-based endpoints to avoid index mismatches
@app.route('/history_chart/product_by_title/<path:title>')
def history_chart_for_title_name(title: str):
    if not os.path.exists(HISTORY_FILE):
        flash("No price history found!", "info")
        return redirect(url_for('index'))

    timestamps = []
    prices = []

    def parse_history_row(row: list[str]):
        if not row:
            return None
        row_title = row[0]
        price_value = None
        price_index = None
        for idx in range(len(row) - 1, -1, -1):
            try:
                price_value = float(str(row[idx]).strip().replace('₹', '').replace(',', ''))
                price_index = idx
                break
            except ValueError:
                continue
        if price_index is None:
            return None
        ts_value = None
        for idx in range(price_index - 1, -1, -1):
            candidate = str(row[idx]).strip()
            try:
                ts_value = datetime.strptime(candidate, "%Y-%m-%d %H:%M")
                break
            except ValueError:
                continue
        if ts_value is None:
            return None
        return row_title, ts_value, float(price_value)

    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            parsed = parse_history_row(row)
            if not parsed:
                continue
            row_title, ts, price = parsed
            if row_title == title:
                timestamps.append(ts)
                prices.append(price)

    if not timestamps:
        flash('No history data for the selected product yet.', 'info')
        return redirect(url_for('all_products_chart'))

    plt.figure(figsize=(10, 5))
    plt.plot(timestamps, prices, marker='o', linestyle='-', color='blue')
    plt.title(f"Price Trend: {title}")
    plt.xlabel("Time")
    plt.ylabel("Price (INR)")
    plt.grid(True)
    plt.tight_layout()

    img = BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return send_file(img, mimetype='image/png')


@app.route('/product_history_chart_by_title/<path:title>')
def product_history_chart_by_title(title: str):
    chart_path = url_for('history_chart_for_title_name', title=title).lstrip('/')
    return render_template('chart.html', product=title, chart_url=chart_path)
# Additional routes for viewing charts and navigation
@app.route('/select_product')
def select_product():
    # Show unique product titles from history so charts map correctly
    if not os.path.exists(HISTORY_FILE):
        flash('No price history found. Run a check first.', 'info')
        return redirect(url_for('index'))

    def parse_history_row(row_local: list[str]):
        if not row_local:
            return None
        title_local = row_local[0]
        # find price index (last numeric)
        price_index_local = None
        for idx in range(len(row_local) - 1, -1, -1):
            try:
                float(str(row_local[idx]).strip().replace('₹', '').replace(',', ''))
                price_index_local = idx
                break
            except ValueError:
                continue
        if price_index_local is None:
            return None
        # ensure a timestamp exists before price
        for idx in range(price_index_local - 1, -1, -1):
            try:
                datetime.strptime(str(row_local[idx]).strip(), "%Y-%m-%d %H:%M")
                return title_local
            except ValueError:
                continue
        return None

    titles = []
    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            t = parse_history_row(row)
            if t and t not in titles:
                titles.append(t)

    if not titles:
        flash('No parsable entries in history.', 'info')
        return redirect(url_for('index'))

    return render_template('select_product.html', titles=titles)


@app.route('/product_chart/<int:product_index>')
def product_chart(product_index: int):
    if not os.path.exists(HISTORY_FILE):
        flash("No price history found!", "info")
        return redirect(url_for('index'))

    # We currently display the overall history chart; per-product history can be added later
    chart_path = url_for('history_chart').lstrip('/')
    return render_template('chart.html', product=f'Product #{product_index + 1}', chart_url=chart_path)


@app.route('/all_products_chart')
def all_products_chart():
    if not os.path.exists(HISTORY_FILE):
        flash("No price history found!", "info")
        return redirect(url_for('index'))

    # Collect unique product titles from history (robust to extra columns)
    unique_titles = []
    with open(HISTORY_FILE, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            if not row:
                continue
            title_candidate = row[0]
            if title_candidate and title_candidate not in unique_titles:
                unique_titles.append(title_candidate)

    if not unique_titles:
        flash("No parsable entries in history.", "info")
        return redirect(url_for('index'))

    return render_template('select_history_product.html', titles=unique_titles)


@app.route('/cart')
def cart():
    return render_template('cart.html')

if __name__ == '__main__':
    app.run(debug=True)
