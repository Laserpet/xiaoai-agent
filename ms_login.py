"""Interactive setup for the account owner, never called by speech."""
import json
import logging
import os
from pathlib import Path
import sys
import uuid

ROOT = Path("/var/lib/lx06-outlook")
CACHE = ROOT/"account.enc"
AUTHORITY="https://login.microsoftonline.com/consumers"
SCOPES=["Calendars.ReadWrite","Mail.ReadBasic"]
sys.path.insert(0,str(Path(__file__).resolve().parent/"msal-lib"))
logging.getLogger("msal").setLevel(logging.CRITICAL)

class SignInRequired(Exception):
    pass

def cipher():
    from cryptography.fernet import Fernet
    return Fernet((Path(os.environ["CREDENTIALS_DIRECTORY"])/"cache.key").read_bytes().strip())

def store(client,cache):
    blob=json.dumps([client,cache.serialize()]).encode()
    path=CACHE.with_suffix(".tmp")
    path.write_bytes(cipher().encrypt(blob))
    path.chmod(0o600)
    path.replace(CACHE)

def application(client,cache):
    import msal
    return msal.PublicClientApplication(client_id=client,authority=AUTHORITY,token_cache=cache,
        instance_discovery=False,enable_pii_log=False,timeout=8)

def access():
    if not CACHE.is_file():
        raise SignInRequired()
    import msal
    token_cache=msal.SerializableTokenCache()
    client,data=json.loads(cipher().decrypt(CACHE.read_bytes()))
    token_cache.deserialize(data)
    app=application(client,token_cache)
    accounts=app.get_accounts()
    if len(accounts)!=1:raise SignInRequired()
    result=app.acquire_token_silent(SCOPES,account=accounts[0])
    if token_cache.has_state_changed:store(client,token_cache)
    if not result or "access_token" not in result:raise SignInRequired()
    return result["access_token"]

def main():
    import msal
    os.umask(0o077)
    if sys.argv[1:]==["--check"]:
        print("MSAL",msal.__version__,"cache encryption available",bool(cipher()),"authorized cache",CACHE.exists())
        return
    if sys.argv[1:]==["--forget"]:
        CACHE.unlink(missing_ok=True)
        print("已清除本机 Outlook 授权缓存。")
        return
    if len(sys.argv)!=2:
        raise SystemExit("请提供个人应用的客户端 ID。")
    client=str(uuid.UUID(sys.argv[1]))
    token_cache=msal.SerializableTokenCache()
    app=application(client,token_cache)
    flow=app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise SystemExit("请核对客户端 ID、账户类型和公共客户端流设置。")
    print("请本人在微软设备登录页完成授权。校对应用名称，只在该页面输入一次性代码。")
    print(flow["verification_uri"],flow["user_code"],flush=True)
    result=app.acquire_token_by_device_flow(flow)
    if "access_token" not in result or len(app.get_accounts())!=1:
        raise SystemExit("授权未完成，请检查授权范围和个人账户。")
    store(client,token_cache)
    print("已保存个人账户授权，音箱可查询日程和未读邮件数。")

if __name__=="__main__":
    try:main()
    except Exception as exc:
        print("未完成授权",type(exc).__name__)
        sys.exit(1)
