import json
import logging
from pathlib import Path
from urllib.parse import urlparse
import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

logging.basicConfig(level="INFO", format="%(levelname)s: %(message)s")

def get_html(url: str) -> str | None:
    """Умное получение HTML: сначала быстро, если не вышло — через браузер."""
    logging.info(f"🔄 Пробуем быстрый статический запрос: {url}")
    try:
        resp = httpx.get(url, timeout=10, follow_redirects=True)
        resp.raise_for_status()
        # Простая эвристика: если в HTML нет тегов, похожих на контент, считаем, что это SPA
        if len(resp.text) < 500 or "<div id=\"app\"></div>" in resp.text or "<script" in resp.text and not resp.text.count("<p"):
            raise ValueError("Страница выглядит пустой или требует JS")
        return resp.text
    except Exception as e:
        logging.warning(f"Статика не сработала ({e}). Запускаем динамический режим (Playwright)...")
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(url, timeout=15000)
                page.wait_for_load_state("networkidle")
                html = page.content()
                browser.close()
                return html
        except Exception as dyn_e:
            logging.error(f"Динамический запрос тоже не удался: {dyn_e}")
            return None

def parse_universal(html: str, container_selector: str = "") -> list[dict]:
    """Универсальный парсер. Если селектор не задан, пытается извлечь заголовки и ссылки."""
    if not html:
        return []
        
    soup = BeautifulSoup(html, "html.parser")
    results = []

    # РЕЖИМ 1: Пользователь указал конкретный блок (например, "div.quote" или "article")
    if container_selector:
        logging.info(f"🔍 Ищем элементы по селектору: '{container_selector}'")
        blocks = soup.select(container_selector)
        if not blocks:
            logging.warning("По этому селектору ничего не найдено. Попробуйте другой.")
        
        for block in blocks:
            # Пытаемся найти заголовок, текст и ссылку внутри блока
            title = block.find(['h1', 'h2', 'h3', 'h4', 'a'])
            text = block.find('p')
            link = block.find('a')
            
            if title or text or link:
                results.append({
                    "title": title.get_text(strip=True) if title else "Без заголовка",
                    "text": text.get_text(strip=True) if text else "",
                    "link": link.get("href") if link else ""
                })
    
    # РЕЖИМ 2: "Умный" сбор всего подряд (если пользователь не знает селекторов)
    else:
        logging.info("🔍 Селектор не указан. Извлекаем все заголовки (H1-H3) и ссылки со страницы.")
        
        # Собираем заголовки
        for tag in soup.find_all(['h1', 'h2', 'h3']):
            results.append({
                "type": "heading",
                "content": tag.get_text(strip=True)
            })
            
        # Собираем значимые ссылки (исключая якоря и js-скрипты)
        for tag in soup.find_all('a', href=True):
            href = tag.get('href')
            text = tag.get_text(strip=True)
            if href.startswith('http') or href.startswith('/'):
                results.append({
                    "type": "link",
                    "text": text if text else "Без текста",
                    "url": href
                })
                
        # Ограничиваем вывод, чтобы не забивать файл мусором, если страница огромная
        if len(results) > 100:
            results = results[:100]
            logging.info("Найдено слишком много элементов, сохранены первые 100.")

    return results

def save_json(data: list[dict], filename: str):
    """Сохраняет данные в JSON."""
    try:
        Path(filename).write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
        logging.info(f"✅ Успех! Сохранено {len(data)} записей в файл: {filename}")
    except IOError as e:
        logging.error(f"❌ Ошибка записи файла {filename}: {e}")

def main():
    print("=" * 50)
    print("🌐 УНИВЕРСАЛЬНЫЙ ПАРСЕР v2.0")
    print("=" * 50)
    
    # 1. Запрашиваем URL
    url = input("🔗 Введите URL сайта для парсинга: ").strip()
    if not url.startswith("http"):
        url = "https://" + url

    # 2. Запрашиваем CSS-селектор (опционально)
    print("\n💡 Подсказка: Если вы знаете CSS-селектор нужного блока (например, '.product', 'article', 'div.quote'), введите его.")
    print("   Если не знаете, просто нажмите Enter, и скрипт попытается извлечь все заголовки и ссылки автоматически.")
    selector = input("🎯 CSS-селектор блока (или Enter для авто-режима): ").strip()

    # 3. Формируем имя файла на основе домена
    domain = urlparse(url).netloc.replace("www.", "").replace(".", "_")
    filename = f"parsed_{domain}.json"

    print("\n⏳ Начинаем работу...")
    
    # 4. Получаем HTML (статика или динамика)
    html = get_html(url)
    
    # 5. Парсим
    data = parse_universal(html, selector)
    
    # 6. Сохраняем
    if data:
        save_json(data, filename)
    else:
        logging.error("😔 Не удалось извлечь данные. Проверьте URL или попробуйте указать другой CSS-селектор.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⏹️ Парсинг прерван пользователем.")