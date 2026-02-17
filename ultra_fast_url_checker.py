import requests
import pandas as pd
import time
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
import logging
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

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
MAX_WORKERS = 20  # Much higher for requests (no browser overhead)
TIMEOUT = 5

# Thread-safe file writing
file_lock = Lock()

def create_session():
    """Create a requests session with retries and proper headers"""
    session = requests.Session()
    
    # Retry strategy
    retry_strategy = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504]
    )
    
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_maxsize=MAX_WORKERS)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    
    # Headers to mimic a real browser
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
    })
    
    return session

def check_url(url, worker_id, session):
    """Check a single URL and return its status"""
    try:
        logger.info(f"Worker {worker_id}: Checking {url}")
        
        # HEAD request first (faster, doesn't download content)
        response = session.head(url, timeout=TIMEOUT, allow_redirects=True)
        
        # If HEAD not allowed, try GET
        if response.status_code == 405:
            response = session.get(url, timeout=TIMEOUT, allow_redirects=True, stream=True)
            # Don't download full content
            response.close()
        
        # Check status code
        if response.status_code == 404:
            status = "404"
        elif response.status_code == 200:
            status = "OK"
        elif response.status_code == 403:
            status = "403_FORBIDDEN"
        elif response.status_code >= 500:
            status = f"{response.status_code}_SERVER_ERROR"
        else:
            status = f"HTTP_{response.status_code}"
            
    except requests.exceptions.Timeout:
        status = "TIMEOUT"
    except requests.exceptions.ConnectionError:
        status = "CONNECTION_ERROR"
    except requests.exceptions.TooManyRedirects:
        status = "TOO_MANY_REDIRECTS"
    except requests.exceptions.SSLError:
        status = "SSL_ERROR"
    except requests.exceptions.RequestException as e:
        status = f"ERROR: {type(e).__name__}"
    except Exception as e:
        status = f"ERROR: {type(e).__name__}"
    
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
    
    # Create sessions for each worker
    sessions = {i: create_session() for i in range(MAX_WORKERS)}
    
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        # Submit all tasks
        future_to_url = {
            executor.submit(check_url, url, i % MAX_WORKERS, sessions[i % MAX_WORKERS]): url 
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
    
    # Close sessions
    for session in sessions.values():
        session.close()
    
    total_time = time.time() - start_time
    logger.info(f"\n{'='*60}")
    logger.info(f"Completed! Processed {completed} URLs in {total_time/60:.2f} minutes")
    logger.info(f"Average rate: {completed/total_time:.2f} URLs/second")
    logger.info(f"Results saved to: {OUTPUT_FILE}")
    logger.info(f"{'='*60}")

if __name__ == "__main__":
    main()
