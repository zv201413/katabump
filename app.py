#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import math
import time
import subprocess
from pathlib import Path
import requests
from seleniumbase import SB

# 从环境变量获取账号密码和 TG 配置
EMAIL        = os.environ.get("KATABUMP_EMAIL") or ""    # 登录邮箱(单账号模式)
PASSWORD     = os.environ.get("KATABUMP_PASSWORD") or "" # 账号密码(单账号模式)
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID") or ""        # tg通知 chat id(可选)
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""      # tg通知bot token(可选)
USERS_JSON   = os.environ.get("USERS_JSON") or ""        # 多账号 JSON(可选)

BASE_URL = "https://dashboard.katabump.com"  # 网站链接

# 当前正在处理的账号(用于 TG 通知脱敏显示)
CURRENT_EMAIL = EMAIL
CURRENT_ACCOUNT_INDEX = 0
ARTIFACTS_DIR = Path("artifacts")


def load_accounts():
    """加载账号列表: 优先 USERS_JSON 多账号, 否则回退单账号环境变量。
    USERS_JSON 格式: [{"username": "xxx", "password": "xxx"}, ...]
    """
    import json as _json
    accounts = []
    if USERS_JSON:
        try:
            data = _json.loads(USERS_JSON)
            for item in data:
                if not isinstance(item, dict):
                    continue
                acct = {
                    "email": str(item.get("username") or item.get("email") or "").strip(),
                    "password": str(item.get("password") or "").strip(),
                }
                if acct["email"] and acct["password"]:
                    accounts.append(acct)
            print(f"✅ 从 USERS_JSON 加载 {len(accounts)} 个账号")
        except Exception as e:
            print(f"⚠️ USERS_JSON 解析失败: {e}")
    if not accounts and EMAIL and PASSWORD:
        accounts.append({"email": EMAIL, "password": PASSWORD})
        print("✅ 使用单账号环境变量 (KATABUMP_EMAIL/KATABUMP_PASSWORD)")
    return accounts

#  Telegram 推送模块
def send_tg_message(status_icon, status_text, time_left=""):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过 Telegram 推送。")
        return

    # 获取北京时间 (UTC+8)
    local_time = time.gmtime(time.time() + 8 * 3600)
    current_time_str = time.strftime("%Y-%m-%d %H:%M:%S", local_time)

    # 邮箱脱敏：保留用户名前2位和后2位，中间用****代替
    if '@' in CURRENT_EMAIL:
        name, domain = CURRENT_EMAIL.split('@', 1)
        if len(name) > 4:
            masked_email = f"{name[:2]}****{name[-2:]}@{domain}"
        else:
            masked_email = f"{name}@{domain}"
    else:
        masked_email = CURRENT_EMAIL[:2] + '****'

    text = (
        f"🇫🇷 katabump 续期通知\n\n"
        f"{status_icon} {status_text}\n"
        f"👤 续期账户: {masked_email}\n"
        f"⏱️ 续期时间: {current_time_str}"
    )

    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text
    }
    
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            print("📩 Telegram 通知发送成功！")
        else:
            print(f"⚠️ Telegram 通知发送失败: {r.text}")
    except Exception as e:
        print(f"⚠️ Telegram 通知发送异常: {e}")

#  页面注入脚本
_EXPAND_JS = """
(function() {
    var ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (!ts) return 'no-turnstile';
    var el = ts;
    for (var i = 0; i < 20; i++) {
        el = el.parentElement;
        if (!el) break;
        var s = window.getComputedStyle(el);
        if (s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflowY === 'hidden')
            el.style.overflow = 'visible';
        el.style.minWidth = 'max-content';
    }
    document.querySelectorAll('iframe').forEach(function(f){
        if (f.src && f.src.includes('challenges.cloudflare.com')) {
            f.style.width = '300px'; f.style.height = '65px';
            f.style.minWidth = '300px';
            f.style.visibility = 'visible'; f.style.opacity = '1';
        }
    });
    return 'done';
})()
"""

_EXISTS_JS = """
var katabumpTurnstileExists = (function(){
    return document.querySelector('input[name="cf-turnstile-response"]') !== null;
})();
return katabumpTurnstileExists;
"""

_SOLVED_JS = """
var katabumpTurnstileSolved = (function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return !!(i && i.value && i.value.length > 20);
})();
return katabumpTurnstileSolved;
"""

_WININFO_JS = """
(function(){
    return {
        sx: window.screenX || 0,
        sy: window.screenY || 0,
        oh: window.outerHeight,
        ih: window.innerHeight
    };
})()
"""

# Cloudflare iframe 可能处于 closed shadow root 中，此时用外层 widget 的矩形。
_TURNSTILE_GEOMETRY_JS = """
var katabumpTurnstileGeometry = (function() {
    var candidates = [];
    var seen = new Set();
    function add(el, source, priority) {
        if (!el || seen.has(el)) return;
        seen.add(el);
        var r = el.getBoundingClientRect();
        var style = window.getComputedStyle(el);
        if (style.visibility === 'hidden' || style.display === 'none') return;
        if (r.width < 250 || r.width > 420 || r.height < 40 || r.height > 120) return;
        if (r.x < 0 || r.y < 0 || r.right > innerWidth || r.bottom > innerHeight) return;
        candidates.push({source: source, priority: priority,
            x: r.x, y: r.y, width: r.width, height: r.height});
    }
    document.querySelectorAll('iframe').forEach(function(el) {
        if ((el.src || '').includes('challenges.cloudflare.com') ||
            /cloudflare|security challenge/i.test(el.title || '')) add(el, 'iframe', 0);
    });
    document.querySelectorAll('.cf-turnstile, [id^="cf-chl-widget-"]').forEach(function(el) {
        add(el, 'widget', 1);
    });
    document.querySelectorAll('input[name="cf-turnstile-response"]').forEach(function(input) {
        var el = input.parentElement;
        for (var i = 0; el && i < 6; i++, el = el.parentElement) {
            if (el.tagName === 'FORM' || el.tagName === 'BODY') break;
            add(el, 'response-parent-' + i, 2);
            Array.from(el.children).forEach(function(child) { add(child, 'response-sibling', 2); });
        }
    });
    candidates.sort(function(a, b) { return a.priority - b.priority ||
        a.width * a.height - b.width * b.height; });
    return {widget: candidates[0] || null, candidates: candidates,
        window: {screenX: window.screenX, screenY: window.screenY,
            innerWidth: innerWidth, innerHeight: innerHeight,
            outerWidth: outerWidth, outerHeight: outerHeight,
            screenWidth: screen.width, screenHeight: screen.height,
            dpr: window.devicePixelRatio}};
})();
return katabumpTurnstileGeometry;
"""

# ===== 自动续期相关 =====

# 在模态框内查找 iframe 并展开，返回点击坐标
_ALTCHA_EXPAND_JS = """
(function() {
    var modal = document.querySelector('div.modal.show') || document;
    var iframes = modal.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var r = iframes[i].getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
            iframes[i].style.width  = '300px';
            iframes[i].style.height = '150px';
            iframes[i].style.minWidth  = '300px';
            iframes[i].style.minHeight = '150px';
            iframes[i].style.visibility = 'visible';
            iframes[i].style.opacity = '1';
            var el = iframes[i];
            for (var j = 0; j < 10; j++) {
                el = el.parentElement;
                if (!el) break;
                el.style.overflow = 'visible';
            }
            var r2 = iframes[i].getBoundingClientRect();
            return { cx: Math.round(r2.x + 30), cy: Math.round(r2.y + r2.height / 2) };
        }
    }
    return null;
})()
"""

# 检测 ALTCHA 是否已验证通过
_ALTCHA_SOLVED_JS = """
(function(){
    var modal = document.querySelector('div.modal.show') || document;
    // hidden input 有值
    var inputs = modal.querySelectorAll('input[type="hidden"]');
    for (var i = 0; i < inputs.length; i++) {
        var n = (inputs[i].name || '').toLowerCase();
        if ((n.includes('altcha') || n.includes('captcha')) &&
            inputs[i].value && inputs[i].value.length > 20) return true;
    }
    // checkbox 变为 disabled
    var cbs = modal.querySelectorAll('input[type="checkbox"]');
    for (var j = 0; j < cbs.length; j++) {
        if (cbs[j].disabled) return true;
    }
    // widget data-state 属性
    var w = modal.querySelector('[data-state="verified"],.altcha--verified,.altcha-verified');
    if (w) return true;
    return false;
})()
"""

#  底层输入工具
def js_fill_input(sb, selector: str, text: str):
    safe_text = text.replace('\\', '\\\\').replace('"', '\\"')
    sb.execute_script(f"""
    (function(){{
        var el = document.querySelector('{selector}');
        if (!el) return;
        var nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        if (nativeInputValueSetter) {{
            nativeInputValueSetter.call(el, "{safe_text}");
        }} else {{
            el.value = "{safe_text}";
        }}
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }})()
    """)

def _activate_window():
    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"], timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def _turnstile_click_point(geometry, environ=None):
    """手动坐标采用桌面截图像素；默认坐标由 widget 和窗口偏移计算。"""
    env = os.environ if environ is None else environ
    manual_x = env.get("TURNSTILE_CLICK_X", "").strip()
    manual_y = env.get("TURNSTILE_CLICK_Y", "").strip()
    if bool(manual_x) != bool(manual_y):
        raise ValueError("TURNSTILE_CLICK_X 和 TURNSTILE_CLICK_Y 必须同时设置")
    if manual_x:
        x, y = float(manual_x), float(manual_y)
        if not all(math.isfinite(v) and v >= 0 for v in (x, y)):
            raise ValueError("手动点击坐标必须是非负有限数值")
        return {"x": round(x), "y": round(y), "source": "manual"}

    widget = geometry.get("widget")
    if not widget:
        raise ValueError("未找到可见 Turnstile widget；请查看截图后设置手动坐标")
    win = geometry["window"]
    offset_x = float(env.get("TURNSTILE_OFFSET_X", "").strip() or "32")
    offset_y = float(env.get("TURNSTILE_OFFSET_Y", "").strip() or widget["height"] / 2)
    if not (0 <= offset_x < widget["width"] and 0 <= offset_y < widget["height"]):
        raise ValueError("点击偏移必须落在 widget 矩形内")
    # X11 / Actions 的默认显示比例为 1；其他比例通过桌面截图标定手动坐标。
    border = max(0, (win["outerWidth"] - win["innerWidth"]) / 2)
    viewport_x = widget["x"] + offset_x
    viewport_y = widget["y"] + offset_y
    return {"x": round(win["screenX"] + border + viewport_x),
            "y": round(win["screenY"] + win["outerHeight"] - win["innerHeight"] - border + viewport_y),
            "viewport_x": viewport_x, "viewport_y": viewport_y, "source": "widget"}


def save_turnstile_diagnostics(sb, stage, geometry=None, point=None):
    """每个账号独立保存页面、桌面、点击标记和几何信息，不保存 token/密码。"""
    folder = ARTIFACTS_DIR / f"account-{CURRENT_ACCOUNT_INDEX:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    if geometry is None:
        try:
            geometry = sb.execute_script(_TURNSTILE_GEOMETRY_JS)
        except Exception as e:
            geometry = {"error": str(e)}
    metadata = {"stage": stage, "geometry": geometry, "click_point": point,
                "click_interval_seconds": 1}
    try:
        # 不同 SeleniumBase 版本的截图参数不同，用 WebDriver 保证路径不被重写。
        sb.driver.save_screenshot(str(folder / f"{stage}-page.png"))
        metadata["page_screenshot_transport"] = "webdriver"
    except Exception as webdriver_error:
        try:
            # UC 断开 WebDriver 后，通过仍连接浏览器的 CDP 保存页面截图。
            sb.cdp.save_screenshot(f"{stage}-page.png", folder=str(folder))
            metadata["page_screenshot_transport"] = "cdp"
        except Exception as cdp_error:
            metadata["page_screenshot_error"] = str(webdriver_error)
            metadata["cdp_screenshot_error"] = str(cdp_error)

    desktop_path = folder / f"{stage}-desktop.png"
    try:
        from PIL import ImageGrab
        ImageGrab.grab(xdisplay=os.environ.get("DISPLAY")).save(desktop_path)
    except Exception:
        try:
            subprocess.run(["scrot", str(desktop_path)], check=True, timeout=5,
                           capture_output=True)
        except Exception as e:
            metadata["desktop_screenshot_error"] = str(e)

    if desktop_path.exists():
        try:
            from PIL import Image, ImageDraw
            with Image.open(desktop_path) as desktop:
                metadata["desktop_size"] = {"width": desktop.width, "height": desktop.height}
                if point:
                    marked = desktop.convert("RGB")
                    draw = ImageDraw.Draw(marked)
                    x, y = point["x"], point["y"]
                    draw.ellipse((x - 12, y - 12, x + 12, y + 12), outline="red", width=2)
                    draw.line((x - 20, y, x + 20, y), fill="red", width=2)
                    draw.line((x, y - 20, x, y + 20), fill="red", width=2)
                    draw.text((max(0, x - 35), max(0, y - 35)), f"({x}, {y})", fill="red")
                    marked.save(folder / f"{stage}-target.png")
        except Exception as e:
            metadata["annotation_error"] = str(e)
    (folder / f"{stage}.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"📸 截图和坐标已保存: {folder}/{stage}*")
    return metadata


def _xdotool_click(x, y):
    # 固定坐标重复点击时 --sync 会等待不存在的鼠标移动事件，造成超时。
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "click", "1"],
                   check=True, timeout=3, capture_output=True)


#  人机验证处理：先截图并计算坐标，然后每秒按固定屏幕坐标点击。
def handle_turnstile(sb) -> bool:
    print("🔍 处理 Cloudflare Turnstile 验证...")
    time.sleep(2)

    # 检查是否已静默通过
    if sb.execute_script(_SOLVED_JS):
        print("✅ 已静默通过")
        return True

    # 尝试展开 Turnstile（防止被父容器 overflow:hidden 裁剪）
    for _ in range(3):
        try: sb.execute_script(_EXPAND_JS)
        except Exception: pass
        time.sleep(0.5)

    _activate_window()
    geometry = sb.execute_script(_TURNSTILE_GEOMETRY_JS) or {}
    point = None
    try:
        point = _turnstile_click_point(geometry)
        max_clicks = int(os.environ.get("TURNSTILE_MAX_CLICKS", "").strip() or "60")
        if not 1 <= max_clicks <= 300:
            raise ValueError("TURNSTILE_MAX_CLICKS 必须在 1 到 300 之间")
    except (ValueError, KeyError, TypeError) as e:
        print(f"❌ 无法准备定时点击: {e}")
        save_turnstile_diagnostics(sb, "coordinate_fail", geometry, point)
        return False

    print(f"📐 Turnstile widget 矩形: {geometry.get('widget')}")
    print(f"📐 当前窗口: {geometry.get('window')}")
    print(f"🎯 固定 GUI 点击坐标: ({point['x']}, {point['y']})，来源: {point['source']}")
    metadata = save_turnstile_diagnostics(sb, "before_click", geometry, point)
    desktop_size = metadata.get("desktop_size")
    if (point["x"] < 0 or point["y"] < 0 or
            (desktop_size and (point["x"] >= desktop_size["width"] or
                              point["y"] >= desktop_size["height"]))):
        print("❌ 点击坐标超出桌面截图范围，请按截图重新设置")
        save_turnstile_diagnostics(sb, "coordinate_fail", geometry, point)
        return False

    next_click = time.monotonic()
    for attempt in range(1, max_clicks + 1):
        time.sleep(max(0, next_click - time.monotonic()))
        if sb.execute_script(_SOLVED_JS):
            print(f"✅ Turnstile 通过（点击 {attempt - 1} 次）")
            save_turnstile_diagnostics(sb, "solved", geometry, point)
            return True
        try:
            _xdotool_click(point["x"], point["y"])
        except (OSError, subprocess.SubprocessError) as e:
            print(f"❌ GUI 点击失败: {e}")
            save_turnstile_diagnostics(sb, "click_error", geometry, point)
            return False
        print(f"🖱️ 第 {attempt}/{max_clicks} 次定时点击 ({point['x']}, {point['y']})")
        # 不补发因慢操作错过的点击，避免瞬间连续点击。
        next_click = max(next_click + 1, time.monotonic())

    # 给最后一次点击一秒钟处理时间，并检查最后一秒内返回的 token。
    time.sleep(max(0, next_click - time.monotonic()))
    if sb.execute_script(_SOLVED_JS):
        print(f"✅ Turnstile 通过（点击 {max_clicks} 次）")
        save_turnstile_diagnostics(sb, "solved", geometry, point)
        return True
    print(f"❌ Turnstile 定时点击 {max_clicks} 次仍未通过")
    save_turnstile_diagnostics(sb, "turnstile_fail", geometry, point)
    return False

#  账户登录
def login(sb, email=None, password=None) -> bool:
    email = email or EMAIL
    password = password or PASSWORD
    print(f"🌐 打开登录页面: {BASE_URL}/auth/login")
    sb.uc_open_with_reconnect(BASE_URL + "/auth/login", reconnect_time=8)
    time.sleep(8)

    # 先等待 Cloudflare 验证通过（最多等 30 秒）
    print("⏳ 等待 Cloudflare 验证通过...")
    cf_passed = False
    for i in range(30):
        page_src = sb.get_page_source() or ""
        if 'input[name="email"]' in page_src.lower() or 'name="email"' in page_src.lower():
            cf_passed = True
            print(f"✅ Cloudflare 验证已通过（{i+1}s）")
            break
        time.sleep(1)
    if not cf_passed:
        print("⚠️ Cloudflare 验证可能未通过，继续尝试...")

    try:
        sb.wait_for_element('input[type="email"]', timeout=15)
    except Exception:
        # 尝试大写选择器作为后备
        try:
            sb.wait_for_element('input[type="Email"]', timeout=5)
        except Exception:
            print("❌ 页面未加载出登录表单")
            cur_url = sb.get_current_url()
            page_title = sb.get_title() or ""
            print(f"  当前 URL: {cur_url}")
            print(f"  当前标题: {page_title}")
            save_turnstile_diagnostics(sb, "login_load_fail")
            return False

    print("🍪 关闭可能的 Cookie 弹窗...")
    try:
        for btn in sb.find_elements("button"):
            if "Accept" in (btn.text or ""):
                btn.click()
                time.sleep(0.5)
                break
    except Exception:
        pass

    print(f"📧 填写邮箱...")
    js_fill_input(sb, 'input[type="email"]', email)
    time.sleep(1)
    
    print("🔑 填写密码...")
    js_fill_input(sb, 'input[type="password"]', password)
    time.sleep(3)

    # 等待 Turnstile 验证框出现（最多 10 秒）
    print("⏳ 等待 Turnstile 验证框出现...")
    ts_found = False
    for i in range(10):
        if sb.execute_script(_EXISTS_JS):
            ts_found = True
            print(f"✅ 检测到 Turnstile（{i+1}s）")
            break
        time.sleep(1)

    if ts_found:
        if not handle_turnstile(sb):
            print("❌ 登录界面的 Turnstile 验证失败")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")

    print("🖱️ 敲击回车提交表单...")
    sb.press_keys('input[name="password"]', '\n')

    print("⏳ 等待登录跳转...")
    for _ in range(12):
        time.sleep(1)
        cur_url = sb.get_current_url().split('?')[0].lower()
        page_title = sb.get_title() or ""
        if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
            break

    cur_url = sb.get_current_url().split('?')[0].lower()
    page_title = sb.get_title() or ""
    if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
        print(f"✅ 登录成功！(URL: {sb.get_current_url()}, Title: {page_title})")
        return True
        
    print(f"❌ 登录失败，页面未跳转到账户页。(URL: {sb.get_current_url()}, Title: {page_title})")
    save_turnstile_diagnostics(sb, "login_failed")
    return False

# ===== 自动续期流程 =====

def _read_alert(sb):
    """读取页面第一个 Bootstrap alert 的文本，找不到返回空串"""
    try:
        el = sb.find_element("div.alert", timeout=4)
        return (el.text or "").strip()
    except Exception:
        return ""


def _goto_server_detail(sb) -> bool:
    """在 Dashboard 首页查找并点击 See 进入服务器详情页"""
    print("\n🖥️  正在进入服务器续期页...")
    time.sleep(5)

    # 检查页面顶部是否已有"还无法续期"全局提示
    alert_text = _read_alert(sb)
    if alert_text and "can't renew" in alert_text.lower():
        # 每天监测,未到续期窗口是常态;仅打印不推送 TG,避免每天刷屏
        print(f"ℹ️  未到续期时间,页面顶部提示: {alert_text}")
        return False

    # 多种选择器尝试查找 See 链接
    selectors = [
        'a[href*="/servers/edit?id="]',
        'td a[href*="/servers/edit"]',
        'table a[href*="/servers/edit"]',
        'table td a',
    ]

    see_link = None
    for sel in selectors:
        try:
            see_link = sb.find_element(sel, timeout=8)
            print(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    # 选择器全部失败，尝试通过文本内容查找
    if see_link is None:
        print("⚠️ 选择器未命中，尝试文本匹配...")
        try:
            for a in sb.find_elements("a"):
                if (a.text or "").strip().lower() == "see":
                    see_link = a
                    print("✅ 通过文本 'See' 找到链接")
                    break
        except Exception:
            pass

    if see_link is None:
        # 打印调试信息帮助排查
        cur_url = sb.get_current_url()
        title = sb.get_title() or ""
        print(f"❌ 未找到 'See' 链接")
        print(f"当前 URL: {cur_url}")
        print(f"页面标题: {title}")
        try:
            links = sb.find_elements("a")
            print(f"     页面共 {len(links)} 个链接:")
            for a in links[:20]:
                href = a.get_attribute("href") or ""
                txt  = (a.text or "").strip()[:30]
                if href:
                    print(f"       - [{txt}] -> {href}")
        except Exception:
            pass
        save_turnstile_diagnostics(sb, "servers_page_fail")
        return False

    print("🖱️  点击 'See' 进入服务器详情页...")
    see_link.click()
    time.sleep(5)
    print(f"📄 当前页面: {sb.get_current_url()}")
    return True


def _open_renew_modal(sb) -> bool:
    """滚动到 Renew 按钮并点击，打开模态框"""
    print("\n🔄 查找 Renew 按钮...")
    try:
        renew_btn = sb.find_element('button[data-bs-target="#renew-modal"]', timeout=10)
    except Exception:
        try:
            renew_btn = sb.find_element('button.btn.btn-outline-primary', timeout=5)
        except Exception:
            print("  ❌ 未找到 Renew 按钮")
            return False

    sb.execute_script("""
        (function(){
            var btn = document.querySelector('button[data-bs-target="#renew-modal"]')
                     || document.querySelector('button.btn.btn-outline-primary');
            if (btn) btn.scrollIntoView({behavior:'smooth',block:'center'});
        })()
    """)
    time.sleep(0.8)
    renew_btn.click()
    print("🖱️ 已点击 Renew 按钮，等待确认框...")
    time.sleep(3)

    try:
        sb.find_element('div.modal.show', timeout=5)
        print("✅ Renew 模态框已弹出")
        return True
    except Exception:
        print("⚠️ 模态框未弹出")
        return False


# def _solve_altcha(sb) -> bool:
#     """处理 ALTCHA 人机验证"""
#     print("\n🔐 处理 ALTCHA 人机验证...")
#     time.sleep(2)
#
#     # 先检查是否已自动通过
#     if sb.execute_script(_ALTCHA_SOLVED_JS):
#         print("✅ ALTCHA 已自动通过")
#         return True
#
#     # 展开模态框内 iframe 并获取坐标
#     coords = None
#     try:
#         coords = sb.execute_script(_ALTCHA_EXPAND_JS)
#     except Exception:
#         pass
#
#     if coords:
#         print(f"  📍 找到模态框内 iframe 坐标: ({coords['cx']}, {coords['cy']})")
#
#     # 最多尝试 3 轮
#     for attempt in range(3):
#         if sb.execute_script(_ALTCHA_SOLVED_JS):
#             print(f"✅ ALTCHA 验证通过（第 {attempt + 1} 轮）")
#             return True
#
#         # 策略 1: xdotool 物理点击 iframe 坐标
#         if coords:
#             try:
#                 wi = sb.execute_script(_WININFO_JS)
#             except Exception:
#                 wi = {"sx": 0, "sy": 0, "oh": 800, "ih": 768}
#             bar = wi["oh"] - wi["ih"]
#             ax  = coords["cx"] + wi["sx"]
#             ay  = coords["cy"] + wi["sy"] + bar
#             print(f"🖱️  ALTCHA点击复选框  ({ax}, {ay})")
#             _xdotool_click(ax, ay)
#
#         # 策略 2: SeleniumBase 原生点击模态框内 iframe 元素
#         try:
#             iframes = sb.find_elements('div.modal.show iframe')
#             for iframe in iframes:
#                 try:
#                     iframe.click()
#                     print("🖱️  SeleniumBase 点击模态框 iframe")
#                 except Exception:
#                     pass
#         except Exception:
#             pass
#
#         # 策略 3: JS 遍历模态框内所有可点击元素
#         sb.execute_script("""
#             (function(){
#                 var modal = document.querySelector('div.modal.show');
#                 if (!modal) return;
#                 // 点击 iframe
#                 var iframes = modal.querySelectorAll('iframe');
#                 for (var i = 0; i < iframes.length; i++) {
#                     iframes[i].click();
#                     iframes[i].dispatchEvent(new MouseEvent('click', {bubbles:true}));
#                 }
#                 // 点击含 checkbox 的 label
#                 var labels = modal.querySelectorAll('label');
#                 for (var j = 0; j < labels.length; j++) {
#                     var txt = (labels[j].textContent || '').toLowerCase();
#                     if (txt.includes('robot') || txt.includes('captcha') || txt.includes('verify'))
#                         labels[j].click();
#                 }
#                 // 点击 checkbox
#                 var cbs = modal.querySelectorAll('input[type="checkbox"]');
#                 for (var k = 0; k < cbs.length; k++) {
#                     if (!cbs[k].disabled) {
#                         cbs[k].click();
#                         cbs[k].dispatchEvent(new MouseEvent('click', {bubbles:true}));
#                     }
#                 }
#             })()
#         """)
#
#         # 等待验证结果
#         for _ in range(6):
#             time.sleep(1)
#             if sb.execute_script(_ALTCHA_SOLVED_JS):
#                 print(f"✅ ALTCHA 验证通过（第 {attempt + 1} 轮）")
#                 return True
#
#         print(f"  ⚠️ 第 {attempt + 1} 轮未通过，重试...")
#         # 重新获取坐标（iframe 可能已重新渲染）
#         try:
#             new_coords = sb.execute_script(_ALTCHA_EXPAND_JS)
#             if new_coords:
#                 coords = new_coords
#         except Exception:
#             pass
#
#     print("  ❌ ALTCHA 3 轮均失败")
#     return False


def _submit_renew(sb):
    """点击模态框内的 Renew 提交按钮"""
    print("🖱️  点击模态框中的 Renew 按钮...")
    try:
        submit = sb.find_element('div.modal-footer button.btn.btn-primary', timeout=10)
        submit.click()
    except Exception:
        sb.execute_script("""
            (function(){
                var m = document.querySelector('button.btn.btn-primary');
                if (!m) return;
                var bs = m.querySelectorAll('button');
                for (var i = 0; i < bs.length; i++)
                    if (/renew/i.test(bs[i].textContent)) bs[i].click();
            })()
        """)
    time.sleep(8)


def _check_renew_result(sb):
    """读取页面 alert 提示，判断续期结果并推送 TG 通知"""
    print("\n📋 检查续期结果...")
    alert_text = _read_alert(sb)
    if not alert_text:
        time.sleep(3)
        alert_text = _read_alert(sb)

    if alert_text:
        print(f"📩 页面提示: {alert_text}")
        low = alert_text.lower()
        if "can't renew" in low or "unable" in low:
            # 未到续期窗口:每天监测会频繁命中,仅打印不推送 TG,避免刷屏
            print("ℹ️ 未到续期时间,跳过 TG 推送")
        elif any(kw in low for kw in ( "renewed", "success", "extended")):
            send_tg_message("✅", "续期成功", alert_text)
        else:
            send_tg_message("ℹ️", "续期操作已执行", alert_text)
    else:
        print("ℹ️ 未检测到明确的提示框，可能续期操作未生效")
        send_tg_message("ℹ️", "续期操作已执行", "未检测到明确提示")


def renew_server(sb):
    """登录成功后调用：自动进入详情页 -> Renew -> ALTCHA -> 提交"""
    print("\n" + "#" * 25)
    print("  开始自动续期流程")
    print("#" * 25)

    if not _goto_server_detail(sb):
        return

    if not _open_renew_modal(sb):
        return

    # altcha_ok = _solve_altcha(sb)
    # if not altcha_ok:
    #     print("⚠️ ALTCHA 验证未通过，仍尝试提交 Renew...")

    _submit_renew(sb)
    _check_renew_result(sb)


def resolve_browser_proxy(environ=None):
    """HTTP_PROXY 优先；配置了 NODE_LINK 时禁止初始化失败后静默直连。"""
    env = os.environ if environ is None else environ
    http_proxy = (env.get("HTTP_PROXY", "").strip()
                  or env.get("http_proxy", "").strip())
    node_link = env.get("NODE_LINK", "").strip()
    legacy_proxy = env.get("PROXY_URL", "").strip()
    if not http_proxy and not node_link and legacy_proxy:
        if legacy_proxy.lower().startswith(("http://", "https://")):
            http_proxy = legacy_proxy
        else:
            node_link = legacy_proxy
    proxy_server = env.get("PROXY_SERVER", "").strip()
    is_proxy = env.get("IS_PROXY", "false").strip().lower() == "true"

    if http_proxy:
        return http_proxy
    if proxy_server:
        return proxy_server
    if is_proxy:
        return "http://127.0.0.1:1081"
    if node_link:
        raise RuntimeError(
            "已配置代理节点，但 sing-box 未成功启用。"
            "请检查工作流的“设置代理”步骤；停止运行，避免使用直连。"
        )
    return None


#  脚本执行入口 (可选代理)
def main():
    print("#" * 25)
    print("   katabump 自动登录续期")
    print("#" * 25)

    try:
        proxy_str = resolve_browser_proxy()
    except RuntimeError as e:
        print(f"❌ {e}")
        raise SystemExit(1)
    sb_kwargs = {"uc": True, "headless": False}

    if proxy_str:
        # 代理地址可能包含账号密码，日志中隐藏认证信息。
        proxy_for_log = ("***@" + proxy_str.rsplit("@", 1)[1]
                         if "@" in proxy_str else proxy_str)
        print(f"🔗 挂载代理: {proxy_for_log}")
        sb_kwargs["proxy"] = proxy_str
    else:
        print("🌐 未使用代理，直连访问")

    accounts = load_accounts()
    if not accounts:
        print("❌ 未配置任何账号: 请设置 USERS_JSON 或 KATABUMP_EMAIL/KATABUMP_PASSWORD")
        raise SystemExit(1)

    print(f"📋 共 {len(accounts)} 个账号待续期")
    login_failed = False
    for idx, acct in enumerate(accounts, 1):
        global CURRENT_EMAIL, CURRENT_ACCOUNT_INDEX
        CURRENT_EMAIL = acct["email"]
        CURRENT_ACCOUNT_INDEX = idx
        print("\n" + "=" * 30)
        print(f"📧 账号 {idx}/{len(accounts)}: {acct['email']}")
        print("=" * 30)

        with SB(**sb_kwargs) as sb:
            try:
                sb.open("https://api.ip.sb/ip")
                print(f"📍  当前出口IP: {sb.get_text('body')}")
            except Exception:
                pass

            try:
                if login(sb, acct["email"], acct["password"]):
                    renew_server(sb)   # 登录成功后自动续期
                else:
                    login_failed = True
                    print(f"\n❌ 账号 {acct['email']} 登录失败，终止后续续期操作。")
                    send_tg_message("❌", "登录失败", "未知")
            except Exception:
                save_turnstile_diagnostics(sb, "unexpected_error")
                raise

    if login_failed:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
