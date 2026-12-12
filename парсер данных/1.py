import json
import logging
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# --- ЛОГИКА ПАРСИНГА ---

def get_html(url: str) -> str | None:
    """Умное получение HTML: сначала быстро, если не вышло — через браузер."""
    try:
        resp = httpx.get(url, timeout=10, follow_redirects=True)
        resp.raise_for_status()
        if len(resp.text) < 500 or "<div id=\"app\"></div>" in resp.text:
            raise ValueError("Страница выглядит пустой или требует JS")
        return resp.text
    except Exception:
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(url, timeout=15000)
                page.wait_for_load_state("networkidle")
                html = page.content()
                browser.close()
                return html
        except Exception as e:
            logging.error(f"Ошибка загрузки {url}: {e}")
            return None

def parse_universal(html: str, selector: str = "") -> list[dict]:
    """Универсальный парсер."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    results = []

    if selector:
        blocks = soup.select(selector)
        for block in blocks:
            title = block.find(['h1', 'h2', 'h3', 'h4', 'a'])
            text = block.find('p')
            link = block.find('a')
            if title or text or link:
                results.append({
                    "title": title.get_text(strip=True) if title else "Без заголовка",
                    "text": text.get_text(strip=True) if text else "",
                    "link": link.get("href") if link else ""
                })
    else:
        for tag in soup.find_all(['h1', 'h2', 'h3']):
            results.append({"type": "heading", "content": tag.get_text(strip=True)})
        for tag in soup.find_all('a', href=True):
            href = tag.get('href')
            if href.startswith('http') or href.startswith('/'):
                results.append({"type": "link", "text": tag.get_text(strip=True) or "Без текста", "url": href})
        if len(results) > 1000: # Ограничим авто-режим, чтобы не перегружать память
            results = results[:1000]
            
    return results

def get_data_size_bytes(data: list[dict]) -> int:
    """Оценивает размер данных в байтах (как если бы мы записали их в JSON)."""
    return len(json.dumps(data, ensure_ascii=False).encode('utf-8'))


# --- ГРАФИЧЕСКИЙ ИНТЕРФЕЙС (GUI) ---

class ScraperApp:
    def __init__(self, root):
        self.root = root
        self.root.title("🕷️ Универсальный Парсер Pro v3.0")
        self.root.geometry("800x600")
        self.root.minsize(700, 500)

        self.url_queue = []
        self.is_scraping = False
        self.total_bytes_scraped = 0
        self.max_bytes = 10 * 1024 * 1024 * 1024  # 10 ГБ по умолчанию

        self.build_ui()
        self.setup_logging()

    def build_ui(self):
        # --- Верхняя панель: Добавление URL ---
        frame_top = ttk.LabelFrame(self.root, text="1. Конструктор URL", padding=10)
        frame_top.pack(fill="x", padx=10, pady=5)

        ttk.Label(frame_top, text="Базовый URL:").grid(row=0, column=0, sticky="w", pady=2)
        self.base_url = ttk.Entry(frame_top, width=50)
        self.base_url.grid(row=0, column=1, padx=5, pady=2)
        self.base_url.insert(0, "https://toscrape.com")

        ttk.Label(frame_top, text="Добавить блок/категорию:").grid(row=1, column=0, sticky="w", pady=2)
        self.path_url = ttk.Entry(frame_top, width=50)
        self.path_url.grid(row=1, column=1, padx=5, pady=2)
        self.path_url.insert(0, "/catalogue/")

        ttk.Button(frame_top, text="➕ Добавить в очередь", command=self.add_to_queue).grid(row=0, column=2, rowspan=2, padx=5)

        # --- Средняя панель: Очередь и Настройки ---
        frame_mid = ttk.Frame(self.root)
        frame_mid.pack(fill="both", expand=True, padx=10, pady=5)

        # Очередь
        queue_frame = ttk.LabelFrame(frame_mid, text="Очередь на парсинг", padding=5)
        queue_frame.pack(side="left", fill="both", expand=True, padx=(0, 5))
        
        self.listbox = tk.Listbox(queue_frame, selectmode=tk.EXTENDED)
        self.listbox.pack(fill="both", expand=True)
        
        btn_remove = ttk.Button(queue_frame, text="❌ Удалить выбранное", command=self.remove_from_queue)
        btn_remove.pack(fill="x", pady=5)

        # Настройки
        settings_frame = ttk.LabelFrame(frame_mid, text="2. Настройки парсинга", padding=10)
        settings_frame.pack(side="right", fill="y", padx=(5, 0))

        ttk.Label(settings_frame, text="CSS Селектор (пусто = всё):").pack(anchor="w", pady=2)
        self.selector = ttk.Entry(settings_frame, width=25)
        self.selector.pack(fill="x", pady=2)
        self.selector.insert(0, "div.row")

        ttk.Label(settings_frame, text="Лимит данных (ГБ):").pack(anchor="w", pady=(10, 2))
        self.limit_gb = ttk.Entry(settings_frame, width=25)
        self.limit_gb.pack(fill="x", pady=2)
        self.limit_gb.insert(0, "10")

        ttk.Label(settings_frame, text="Имя файла:").pack(anchor="w", pady=(10, 2))
        self.filename = ttk.Entry(settings_frame, width=25)
        self.filename.pack(fill="x", pady=2)
        self.filename.insert(0, "result.json")

        # --- Нижняя панель: Управление и Лог ---
        frame_bottom = ttk.Frame(self.root)
        frame_bottom.pack(fill="both", expand=True, padx=10, pady=5)

        self.btn_start = ttk.Button(frame_bottom, text="▶️ ЗАПУСТИТЬ ПАРСИНГ", command=self.start_scraping)
        self.btn_start.pack(fill="x", pady=5)

        self.progress = ttk.Progressbar(frame_bottom, orient="horizontal", mode="indeterminate")
        self.progress.pack(fill="x", pady=5)

        log_frame = ttk.LabelFrame(frame_bottom, text="Лог выполнения", padding=5)
        log_frame.pack(fill="both", expand=True)
        
        self.log_text = tk.Text(log_frame, height=8, state="disabled", font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True)

    def setup_logging(self):
        class TextHandler(logging.Handler):
            def __init__(self, text_widget):
                super().__init__()
                self.text_widget = text_widget

            def emit(self, record):
                msg = self.format(record)
                def append():
                    self.text_widget.configure(state="normal")
                    self.text_widget.insert("end", msg + "\n")
                    self.text_widget.see("end")
                    self.text_widget.configure(state="disabled")
                self.text_widget.after(0, append)

        logger = logging.getLogger()
        logger.setLevel(logging.INFO)
        logger.addHandler(TextHandler(self.log_text))

    def log(self, message, level="info"):
        if level == "error": logging.error(message)
        elif level == "warning": logging.warning(message)
        else: logging.info(message)

    def add_to_queue(self):
        base = self.base_url.get().strip()
        path = self.path_url.get().strip()
        if not base:
            messagebox.showwarning("Ошибка", "Введите базовый URL!")
            return
        
        full_url = urljoin(base, path)
        if full_url not in self.url_queue:
            self.url_queue.append(full_url)
            self.listbox.insert("end", full_url)
            self.path_url.delete(0, "end") # Очистить поле пути для следующего

    def remove_from_queue(self):
        selected = self.listbox.curselection()
        for i in reversed(selected):
            self.listbox.delete(i)
            del self.url_queue[i]

    def start_scraping(self):
        if not self.url_queue:
            messagebox.showwarning("Ошибка", "Очередь пуста! Добавьте URL.")
            return

        try:
            self.max_bytes = float(self.limit_gb.get()) * 1024 * 1024 * 1024
        except ValueError:
            messagebox.showerror("Ошибка", "Некорректный лимит ГБ. Используйте число (например, 10)")
            return

        self.is_scraping = True
        self.total_bytes_scraped = 0
        self.btn_start.config(state="disabled", text="⏳ Работает...")
        self.progress.start()
        self.log_text.configure(state="normal")
        self.log_text.delete(1.0, "end")
        self.log_text.configure(state="disabled")

        # Запуск в отдельном потоке, чтобы GUI не завис
        threading.Thread(target=self.scrape_worker, daemon=True).start()

    def scrape_worker(self):
        filename = self.filename.get().strip() or "result.json"
        selector = self.selector.get().strip()
        all_data = []

        self.log(f"🚀 Начало парсинга. Лимит: {self.limit_gb.get()} ГБ")

        for url in self.url_queue:
            if not self.is_scraping:
                self.log("⏹️ Парсинг остановлен пользователем.", "warning")
                break

            # Проверка лимита ПЕРЕД началом новой страницы
            if self.total_bytes_scraped >= self.max_bytes:
                self.log(f"🛑 Достигнут лимит в {self.limit_gb.get()} ГБ! Остановка.", "warning")
                break

            self.log(f"🔄 Обработка: {url}")
            html = get_html(url)
            
            if html:
                data = parse_universal(html, selector)
                new_size = get_data_size_bytes(data)
                
                # Проверка лимита ПОСЛЕ получения данных
                if self.total_bytes_scraped + new_size > self.max_bytes:
                    self.log("⚠️ Эта страница превысит лимит. Останавливаемся.", "warning")
                    break
                
                all_data.extend(data)
                self.total_bytes_scraped += new_size
                
                current_gb = self.total_bytes_scraped / (1024**3)
                self.log(f"✅ Успешно. Добавлено записей: {len(data)}. Всего собрано: {current_gb:.4f} ГБ")
                
                # Периодическое сохранение на диск, чтобы не забивать оперативную память
                if len(all_data) > 5000:
                    self.save_to_file(all_data, filename)
                    all_data = [] # Очистить память
            else:
                self.log(f"❌ Не удалось получить данные с {url}", "error")

        # Финальное сохранение остатка
        if all_data:
            self.save_to_file(all_data, filename)

        self.is_scraping = False
        self.root.after(0, self.on_scraping_finished)

    def save_to_file(self, data, filename):
        try:
            # Если файл существует, мы могли бы дописывать, но для простоты перезапишем 
            # (в продакшене лучше использовать jsonlines или дописывание)
            Path(filename).write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
            self.log(f"💾 Промежуточное/финальное сохранение в {filename}")
        except Exception as e:
            self.log(f"❌ Ошибка сохранения: {e}", "error")

    def on_scraping_finished(self):
        self.progress.stop()
        self.btn_start.config(state="normal", text="▶️ ЗАПУСТИТЬ ПАРСИНГ")
        self.log("🏁 Парсинг завершен!")
        messagebox.showinfo("Готово", f"Парсинг завершен!\nСобрано данных: ~{self.total_bytes_scraped / (1024**3):.4f} ГБ")


if __name__ == "__main__":
    root = tk.Tk()
    app = ScraperApp(root)
    root.mainloop()