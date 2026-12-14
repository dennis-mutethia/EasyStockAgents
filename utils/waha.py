import logging
import os
from dotenv import load_dotenv
import requests

# Configure logging for debugging and monitoring
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv() 

class WAHA():
    def __init__(self):
        self.base_url = os.getenv("WAHA_HOST")
        self.session = os.getenv("WAHA_SESSION", 'default')
        self.timeout = int(os.getenv("HTTP_TIMEOUT_SEC", "30"))
        self.headers = {
            'Content-Type': 'application/json',
            'X-Api-Key': os.getenv("WAHA_API_KEY"),
            'ngrok-skip-browser-warning': '1',
        }   

    def send_text(self, phone, message, mentions=None):
        url = f'{self.base_url}/api/sendText'

        # Prepare the data to be sent
        data={ 
            "session": self.session,
            "chatId": phone,
            "text": message,
            "linkPreview": True,
            "linkPreviewHighQuality": True,
            "mentions": mentions if mentions else []
        }
        
        logger.info(data)
        logger.info(self.session)
        logger.info(self.headers)

        try:
            # Make the POST request with a timeout to avoid hanging indefinitely
            response = requests.post(url, headers=self.headers, json=data, timeout=self.timeout)            
            #logger.info(response.text)

            response.raise_for_status()
            response_json = response.json()
            return response_json

        except requests.exceptions.Timeout as e:
            logger.error("Request timed out: %s", e)
            return None
        except requests.exceptions.RequestException as e:
            logger.error("Request failed: %s", e)
            return None
        except Exception as e:
            logger.error(e)
            return None  
