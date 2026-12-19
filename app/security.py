import hashlib,hmac
from urllib.parse import parse_qsl
def validate_init_data(init_data,bot_token):
 if not init_data:return False
 try:
  data=dict(parse_qsl(init_data,keep_blank_values=True)); received=data.pop('hash')
  check='\n'.join(f'{k}={v}' for k,v in sorted(data.items()))
  secret=hmac.new(b'WebAppData',bot_token.encode(),hashlib.sha256).digest()
  return hmac.compare_digest(hmac.new(secret,check.encode(),hashlib.sha256).hexdigest(),received)
 except Exception:return False
