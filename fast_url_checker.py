import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.common.exceptions import TimeoutException, WebDriverException
import pandas as pd
import time
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
INPUT_FILE = "INPUT_FILE.csv"
OUTPUT_FILE = "OUTPUT_FILE.csv"
COL_NAME = "profile_picture"
MAX_WORKERS = 5  # Number of parallel browsers (adjust based on your CPU/RAM)
TIMEOUT = 5  # Reduced timeout for faster processing

# Thread-safe file writing
file_lock = Lock()

def create_driver():
    """Create a headless undetected Chrome driver"""
    options = uc.ChromeOptions()
    options.add_argument("--headless=new")  # New headless mode
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-logging")
    options.add_argument("--log-level=3")
    options.add_argument("--silent")
    options.page_load_strategy = 'eager'  # Don't wait for full page load
    
    try:
        driver = uc.Chrome(options=options, version_main=144)
        driver.set_page_load_timeout(TIMEOUT)
        return driver
    except Exception as e:
        logger.error(f"Failed to create driver: {e}")
        return None

def is_404(driver):
    """Check if page is a 404 error"""
    try:
        title = driver.title.lower()
        page_source = driver.page_source.lower()
        
        not_found_signals = [
            "404",
            "page not found",
            "not found",
            "doesn't exist",
            "does not exist",
            "error 404",
            "file not found"
        ]
        
        return any(signal in title or signal in page_source for signal in not_found_signals)
    except Exception:
        return False

def check_url(url, worker_id):
    """Check a single URL and return its status"""
    driver = None
    try:
        driver = create_driver()
        if not driver:
            return {"url": url, "status": "ERROR: Failed to create driver"}
        
        logger.info(f"Worker {worker_id}: Checking {url}")
        
        driver.get(url)
        time.sleep(1)  # Minimal wait
        
        if is_404(driver):
            status = "404"
        else:
            status = "OK"
            
    except TimeoutException:
        status = "TIMEOUT"
    except WebDriverException as e:
        if "net::ERR_NAME_NOT_RESOLVED" in str(e):
            status = "DNS_ERROR"
        elif "net::ERR_CONNECTION_REFUSED" in str(e):
            status = "CONNECTION_REFUSED"
        else:
            status = f"ERROR: {type(e).__name__}"
    except Exception as e:
        status = f"ERROR: {type(e).__name__}"
    finally:
        if driver:
            try:
                driver.quit()
            except:
                pass
    
    return {"url": url, "status": status}

def append_to_csv(result, output_file):
    """Thread-safe append to CSV"""
    with file_lock:
        df = pd.DataFrame([result])
        if not os.path.exists(output_file):
            df.to_csv(output_file, index=False)
        else:
            df.to_csv(output_file, mode='a', index=False, header=False)

def main():
    # Load input URLs
    logger.info(f"Loading URLs from {INPUT_FILE}")
    df = pd.read_csv(INPUT_FILE)
    urls = df[COL_NAME].tolist()
    
    # Remove duplicates and NaN values
    urls = [url for url in urls if pd.notna(url)]
    urls = list(dict.fromkeys(urls))  # Remove duplicates while preserving order
    
    logger.info(f"Total URLs to process: {len(urls)}")
    
    # Load already processed URLs
    processed_urls = set()
    if os.path.exists(OUTPUT_FILE):
        df_existing = pd.read_csv(OUTPUT_FILE)
        processed_urls = set(df_existing['url'].tolist())
        logger.info(f"Already processed: {len(processed_urls)} URLs")
    
    # Filter out processed URLs
    urls_to_process = [url for url in urls if url not in processed_urls]
    logger.info(f"Remaining to process: {len(urls_to_process)} URLs")
    
    if not urls_to_process:
        logger.info("No URLs to process. Exiting.")
        return
    
    # Process URLs in parallel
    start_time = time.time()
    completed = 0
    
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        # Submit all tasks
        future_to_url = {
            executor.submit(check_url, url, i % MAX_WORKERS): url 
            for i, url in enumerate(urls_to_process)
        }
        
        # Process completed tasks
        for future in as_completed(future_to_url):
            try:
                result = future.result()
                append_to_csv(result, OUTPUT_FILE)
                completed += 1
                
                # Progress update
                elapsed = time.time() - start_time
                rate = completed / elapsed if elapsed > 0 else 0
                remaining = len(urls_to_process) - completed
                eta = remaining / rate if rate > 0 else 0
                
                logger.info(
                    f"Progress: {completed}/{len(urls_to_process)} "
                    f"({completed/len(urls_to_process)*100:.1f}%) | "
                    f"Rate: {rate:.2f} URL/s | "
                    f"ETA: {eta/60:.1f} min | "
                    f"{result['url']} -> {result['status']}"
                )
                
            except Exception as e:
                logger.error(f"Task failed: {e}")
    
    total_time = time.time() - start_time
    logger.info(f"\n{'='*60}")
    logger.info(f"Completed! Processed {completed} URLs in {total_time/60:.2f} minutes")
    logger.info(f"Average rate: {completed/total_time:.2f} URLs/second")
    logger.info(f"Results saved to: {OUTPUT_FILE}")
    logger.info(f"{'='*60}")

if __name__ == "__main__":
    main()
