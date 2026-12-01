#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Установщик IPA на iPhone по кабелю, управляемый с сайта.

Сайт записывает команду в секретный GitHub Gist, этот скрипт каждые несколько секунд
проверяет Gist, находит нужный .ipa в папке ipa/ и ставит его на подключённый по USB
iPhone (через ideviceinstaller). Результат пишется обратно в Gist, сайт его показывает.

Если iPhone ещё не подключён или на нём не подтвердили доверие, скрипт не отказывается,
а ждёт (до WAIT_DEVICE_TIMEOUT) и пишет в Gist, чего именно ждёт, — сайт показывает
это шагами: связь с Mac -> кабель -> «Доверять» -> установка -> готово.

Настройка — файл mac_config.json рядом со скриптом:
    {"gist_id": "<id гиста>", "token": "<токен GitHub с правом на гисты>"}

Проверка настройки без телефона:
    python3 mac_usb_watcher.py --check
"""
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "mac_config.json")
IPA_DIR = os.path.join(BASE_DIR, "ipa")
STATUS_FILENAME = "lite_status.json"
GIST_API_BASE = os.environ.get("LITE_GIST_API_BASE", "https://api.github.com")  # адрес API; подменяется только автотестами
POLL_INTERVAL = 3           # секунд между проверками Gist (чтение лимита GitHub не расходует)
HEARTBEAT_INTERVAL = 600    # секунд между отметками «Mac онлайн»: GitHub разрешает лишь 100 изменений гиста в час
INSTALL_TIMEOUT = 900       # лимит на установку одного IPA, секунд
WAIT_DEVICE_TIMEOUT = 600   # сколько ждать, пока iPhone подключат и подтвердят доверие, секунд
TOOLS = ("idevice_id", "ideviceinfo", "ideviceinstaller")
BREW_CMD = "brew install libimobiledevice ideviceinstaller"

# Каталог сайта: id приложения -> имя папки приложения (тот же список, что RAW_APPS в index.html).
# Файлы .ipa ищутся в папке ipa/ по id или по этому имени; версия на конце не важна.
APP_FOLDERS = {
    "advance": "Advance 1.2",
    "android_emu": "Android emulator",
    "happ_lite": "Happ Lite 5.8.1",
    "otp_bank": "OTP_Bank_2.21.0",
    "premier": "Premier",
    "rutube": "Rutube",
    "rutube_studio": "Rutube_Studio_(RStudio)",
    "vk_mail": "VK Почта",
    "yandex_pay": "Yandex Pay 0.234.4",
    "yota": "Yota",
    "avito": "Авито",
    "vk_video": "ВК_Видео",
    "vk_video_live": "ВК_Видео_Live",
    "vk_messenger": "ВК_Мессенджер",
    "vk_music": "ВК_Музыка",
    "vk": "ВКонтакте",
    "vk_vkusnyashka": "ВКонтакте_(Вкусняшка)",
    "vk_vodvore": "ВКонтакте_(Во_дворе)",
    "vtb": "ВТБ 2.0.1",
    "gazprombank": "Газпромбанк 6.1.3",
    "domru": "Дом.ру_(Мой_NTS)",
    "ivi": "Иви",
    "max_new": "Макс новый",
    "max_old": "Макс старый",
    "mts_partner": "МТС_Партнёр",
    "novikombank": "Новикомбанк_(LogistIn)",
    "ok": "Одноклассники 11.63.1",
    "mailru": "Почта_Mail.ru",
    "sber": "Сбер 17.6.1",
    "sberzvuk": "СберЗвук_(Мой_поток)",
    "sogaz": "СОГАЗ",
    "tbank": "Т-Банк",
    "tbank_biz": "Т-Банк (Бизнес)",
    "sber_smarthome": "Умный_дом_Sber 26.10.1001",
    "uchiru": "Учи.Ру_1.07_",
}

# Подпись вручную: id приложения с сайта -> имя файла в папке ipa/.
# Нужна только если файл назван иначе, чем id или имя из каталога выше.
APP_IPA_MAP = {
    # "sber": "Сбер.ipa",
}

GIST_ID = ""
GITHUB_TOKEN = ""
WRITES_LEFT = None  # сколько изменений гиста ещё осталось в этом часу (None — GitHub ещё не сообщал)
INSTALLER_STYLE = None  # "command" — `install PATH` (версии 1.2.0+), "legacy" — `-i PATH` (версии до 1.1.1)


# ---------- Настройка ----------

def load_config():
    cfg = {}
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fh:
                cfg = json.load(fh)
        except ValueError:
            sys.exit("[!] mac_config.json повреждён: это не JSON.")
    gist_id = cfg.get("gist_id") or os.environ.get("LITE_GIST_ID") or ""
    token = cfg.get("token") or os.environ.get("LITE_GITHUB_TOKEN") or ""
    if not gist_id.strip() or not token.strip():
        sys.exit(
            "[!] Не заданы настройки. Создайте рядом со скриптом файл mac_config.json:\n"
            '    {"gist_id": "<id гиста>", "token": "<токен GitHub>"}\n'
            "  gist_id — хвост адреса гиста, token — создаётся на github.com/settings/tokens\n"
            "  (права: только Gists -> Read and write)."
        )
    return gist_id.strip(), token.strip()


def check_tools():
    missing = [t for t in TOOLS if shutil.which(t) is None]
    if not missing:
        style = detect_installer_style()
        print("[*] ideviceinstaller: синтаксис " + ("install PATH (новая версия)" if style == "command" else "-i PATH (старая версия)"))
        return
    print(f"[!] Не найдены программы: {', '.join(missing)}")
    if sys.platform == "darwin" and shutil.which("brew"):
        answer = input(f"    Установить их командой `{BREW_CMD}`? [y/N] ").strip().lower()
        if answer == "y":
            subprocess.run(BREW_CMD, shell=True)
            missing = [t for t in TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(
            f"[!] Установите их и запустите скрипт снова:\n"
            f"    {BREW_CMD}\n"
            "    (Homebrew ставится по инструкции с https://brew.sh)"
        )
    print("[*] ideviceinstaller: синтаксис " + ("install PATH (новая версия)" if detect_installer_style() == "command" else "-i PATH (старая версия)"))


def detect_installer_style():
    """Определяет по справке, в какой форме установленная ideviceinstaller принимает команды."""
    global INSTALLER_STYLE
    if INSTALLER_STYLE is None:
        code, out = run(["ideviceinstaller", "--help"], timeout=15)
        INSTALLER_STYLE = "legacy" if code == 0 and "--install" in out else "command"
    return INSTALLER_STYLE


def install_command(udid, ipa_path):
    # ключи идут до команды: на Mac аргументы после слова-команды уже не разбираются как ключи
    if detect_installer_style() == "legacy":
        return ["ideviceinstaller", "-u", udid, "-i", ipa_path]
    return ["ideviceinstaller", "-u", udid, "install", ipa_path]


def list_command(udid, bundle_id):
    if detect_installer_style() == "legacy":
        return ["ideviceinstaller", "-u", udid, "-l"]
    return ["ideviceinstaller", "-u", udid, "-b", bundle_id, "list"]


# ---------- Gist ----------

class GistError(Exception):
    def __init__(self, message, fatal=False, retry_after=0):
        super().__init__(message)
        self.fatal = fatal
        self.retry_after = retry_after


def gist_call(method, body=None):
    # параметр t в адресе обходит кэш: GitHub кэширует чтение гиста на 60 секунд
    req = urllib.request.Request(
        f"{GIST_API_BASE}/gists/{GIST_ID}?t={int(time.time() * 1000)}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Cache-Control": "no-cache",
            "User-Agent": "lite-mac-installer",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            note_writes_left(resp.headers)
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace").lower()
        if e.code == 401:
            raise GistError("токен GitHub не принимается (401) — создайте новый", fatal=True)
        if e.code == 403 and "rate limit" in detail:
            # у GitHub отдельный лимит: не больше 100 изменений гиста в час (чтение не считается)
            note_writes_left(e.headers)
            reset = e.headers.get("X-RateLimit-Reset")
            pause = max(int(reset) - int(time.time()), 60) if reset and str(reset).isdigit() else 60
            raise GistError(f"GitHub исчерпал лимит изменений гиста (100 в час) — запись снова возможна через {pause // 60 + 1} мин",
                            retry_after=pause)
        if e.code == 403:
            raise GistError("у токена нет права на гисты (403) — нужны Gists: Read and write", fatal=True)
        if e.code == 404:
            raise GistError("гист не найден (404) — проверьте gist_id и право токена на гисты", fatal=True)
        raise GistError(f"GitHub API ответил кодом {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise GistError(f"нет связи с GitHub API: {e}")
    except ValueError:
        raise GistError("GitHub вернул ответ не в JSON")


def note_writes_left(headers):
    """Запоминает, сколько изменений гиста ещё осталось в этом часу (GitHub сообщает в заголовке)."""
    global WRITES_LEFT
    if headers.get("X-RateLimit-Resource") == "gist_update":
        remaining = headers.get("X-RateLimit-Remaining")
        if remaining and str(remaining).isdigit():
            WRITES_LEFT = int(remaining)


def read_gist_status():
    data = gist_call("GET")
    info = (data.get("files") or {}).get(STATUS_FILENAME) or {}
    content = info.get("content") or ""
    try:
        return json.loads(content) if content.strip() else {}
    except ValueError:
        print("[!] В гисте лежит не JSON — считаю, что команд нет.")
        return {}


def write_gist_status(status):
    gist_call("PATCH", {"files": {STATUS_FILENAME: {"content": json.dumps(status, ensure_ascii=False)}}})


def write_gist_status_retry(status, attempts=3):
    """Записывает важный статус (ход установки); исчерпанный лимит GitHub пережидает до сброса."""
    attempt = 0
    while True:
        try:
            write_gist_status(status)
            return True
        except GistError as e:
            if e.fatal:
                raise
            print(f"[!] Не удалось записать статус в гист ({e})")
            if e.retry_after:
                time.sleep(min(e.retry_after, 300))
                continue
            attempt += 1
            if attempt >= attempts:
                return False
            time.sleep(2 * attempt)


def heartbeat_allowed():
    """Отметку «Mac онлайн» не пишем, если запас изменений гиста на исходе: он нужен для установок."""
    return WRITES_LEFT is None or WRITES_LEFT > 30


# ---------- Файлы IPA ----------

def name_keys(text):
    """Варианты имени для сравнения: без регистра/пробелов/подчёркиваний и без версии на конце."""
    base = re.sub(r"[\s_]+", "", unicodedata.normalize("NFC", text)).casefold()
    return {base, re.sub(r"\d+(?:\.\d+)*$", "", base)}


def list_ipa_files():
    if not os.path.isdir(IPA_DIR):
        return []
    return sorted(f for f in os.listdir(IPA_DIR) if f.lower().endswith(".ipa"))


def find_ipa_file(app_id):
    """Путь к .ipa для приложения: сначала APP_IPA_MAP, потом id и имя из каталога."""
    wanted = set()
    for name in (APP_IPA_MAP.get(app_id), app_id, APP_FOLDERS.get(app_id)):
        if name:
            wanted |= name_keys(name)
    for name in list_ipa_files():
        if name_keys(name[:-4]) & wanted:
            return os.path.join(IPA_DIR, name)
    return None


def report_ipa_files():
    """Печатает, какие .ipa найдены и какие приложения из каталога они закрывают."""
    ipa_files = list_ipa_files()
    found = {}
    for app_id in APP_FOLDERS:
        path = find_ipa_file(app_id)
        if path:
            found[app_id] = path
    print(f"[*] Файлов .ipa в папке: {len(ipa_files)}; приложений из каталога закрыто: {len(found)}")
    for app_id, path in found.items():
        print(f"    {app_id} -> {os.path.basename(path)}")
    unmatched = [f for f in ipa_files if os.path.join(IPA_DIR, f) not in found.values()]
    if unmatched:
        print("[!] Не входят в каталог сайта (если имя написано иначе — добавьте пару в APP_IPA_MAP):")
        for f in unmatched:
            print(f"    {f}")
    if not ipa_files:
        print(f"[!] Папка пустая — положите файлы .ipa сюда: {IPA_DIR}")


# ---------- iPhone ----------

UDID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{16}$|^[0-9a-f]{40}$", re.I)
APP_PLIST_RE = re.compile(r"Payload/[^/]+\.app/Info\.plist$", re.I)


def run(cmd, timeout=60):
    """Запускает программу и возвращает (код выхода, общий вывод)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "превышено время ожидания"
    except OSError as e:
        return 127, f"не удалось запустить {cmd[0]}: {e}"
    return proc.returncode, f"{proc.stdout}\n{proc.stderr}".strip()


def list_devices():
    """UDID всех iPhone, подключённых по кабелю."""
    code, out = run(["idevice_id", "-l"], timeout=15)
    if code != 0:
        return []
    return [line.strip() for line in out.splitlines() if UDID_RE.match(line.strip())]


def get_usb_state():
    """trusted / untrusted / disconnected — состояние iPhone по кабелю."""
    devices = list_devices()
    if not devices:
        return "disconnected"
    code, _ = run(["ideviceinfo", "-u", devices[0], "-k", "DeviceName"], timeout=15)
    return "trusted" if code == 0 else "untrusted"


def check_ipa_signature(ipa_path, udid):
    """По встроенному профилю проверяет, может ли этот IPA встать на данный iPhone.

    Останавливает только заведомо безнадёжные случаи: испорченный архив, в котором
    нет приложения, истёкший профиль, чужой UDID. IPA из App Store таким проверкам
    не поддаётся — его принимает или нет сам iPhone (нужен вход в App Store под той
    учёткой, на которую куплено приложение), поэтому скрипт его не блокирует.
    """
    prefix = ""
    try:
        with zipfile.ZipFile(ipa_path) as archive:
            names = archive.namelist()
            if not any(APP_PLIST_RE.search(n) for n in names):
                return False, "в архиве нет Payload/Имя.app — это не IPA", "unknown"
            if not any(APP_PLIST_RE.match(n) for n in names):
                prefix = "сверху лишняя папка, устройство может не принять; "
            profiles = sorted((n for n in names if n.lower().endswith(".app/embedded.mobileprovision")), key=len)
            raw = archive.read(profiles[0]) if profiles else None
    except (zipfile.BadZipFile, OSError) as e:
        return False, f"IPA не читается как архив: {e}", "unknown"
    if raw is None:
        return True, prefix + "встроенного профиля нет — похоже на IPA из App Store", "appstore"

    start, end = raw.find(b"<?xml"), raw.find(b"</plist>")
    try:
        prov = plistlib.loads(raw[start:end + len(b"</plist>")]) if start != -1 and end != -1 else None
    except Exception:
        prov = None
    if not prov:
        return False, "профиль подписи внутри IPA не читается", "unknown"

    expires = prov.get("ExpirationDate")
    if expires and expires < datetime.now(timezone.utc).replace(tzinfo=None):
        return False, f"профиль подписи истёк {expires:%d.%m.%Y} — IPA нужно переподписать", "unknown"

    devices = prov.get("ProvisionedDevices")
    if devices is not None:
        if udid not in devices:
            return False, "IPA подписан не для этого iPhone (его UDID нет в профиле) — IPA нужно переподписать", "adhoc"
        return True, prefix + "профиль ad hoc/разработчика, этот iPhone есть в профиле", "adhoc"
    if prov.get("ProvisionsAllDevices"):
        return True, prefix + "корпоративный профиль", "enterprise"
    return True, prefix + "профиль без списка устройств", "unknown"


def read_bundle_id(ipa_path):
    """CFBundleIdentifier из Info.plist внутри IPA; None, если прочитать не удалось."""
    try:
        with zipfile.ZipFile(ipa_path) as archive:
            name = next(n for n in archive.namelist() if APP_PLIST_RE.match(n))
            return plistlib.loads(archive.read(name)).get("CFBundleIdentifier") or None
    except Exception:
        return None


def is_app_installed(udid, bundle_id, attempts=5):
    """Спрашивает у iPhone список приложений: True — bundle id есть, False — нет, None — список не получен."""
    for attempt in range(attempts):
        code, out = run(list_command(udid, bundle_id), timeout=30)
        if code == 0:
            if re.search(r"(?m)(?:^|, )" + re.escape(bundle_id) + r"(?:$|, )", out):
                return True
        elif attempt == attempts - 1:
            return None
        time.sleep(3)
    return False


def install_ipa_to_device(ipa_path):
    devices = list_devices()
    if not devices:
        return False, "iPhone отключился"
    udid = devices[0]

    ok, note, kind = check_ipa_signature(ipa_path, udid)
    print(f"[*] Подпись: {note}")
    if not ok:
        return False, note

    code, out = run(install_command(udid, ipa_path), timeout=INSTALL_TIMEOUT)
    if code != 0:
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        msg = " | ".join(lines[-3:])[-300:] or f"ideviceinstaller завершился с кодом {code}"
        if "signed resource has been added" in out.lower():
            msg += " (IPA изменён после скачивания — расшифрован или перепакован; такой по кабелю не ставится)"
        return False, msg

    # программа установки отчитывается об успехе до того, как iPhone решит, принимать ли приложение
    bundle_id = read_bundle_id(ipa_path)
    if bundle_id:
        print("[*] Проверяю по списку приложений, что оно появилось на iPhone…")
        if is_app_installed(udid, bundle_id) is False:
            return False, ("iPhone не принял приложение, хотя установка прошла без ошибок. "
                           "Для IPA из App Store так бывает, когда вход в App Store на iPhone выполнен под другой учёткой")
    if kind == "enterprise":
        return True, "Если приложение не запускается, доверьте разработчика: Настройки → Основные → VPN и управление устройством"
    return True, ""


# ---------- Команды ----------

def wait_for_device(base, usb_state):
    """Ждёт, пока iPhone подключат кабелем и подтвердят доверие, и пишет в гист, чего ждём.

    Возвращает None, когда телефон готов, или статус с ошибкой, если время вышло.
    """
    deadline = time.time() + WAIT_DEVICE_TIMEOUT
    reason = None
    while time.time() < deadline:
        if usb_state == "trusted":
            return None
        wanted = "cable" if usb_state == "disconnected" else "trust"
        if wanted != reason:  # пишем только при смене этапа: расходуем лимит изменений гиста
            print("[*] Жду, пока iPhone подключат кабелем…" if wanted == "cable"
                  else "[!] Жду: на iPhone нажмите «Доверять» этому компьютеру")
            reason = wanted
            write_gist_status_retry(dict(base, cmd_status="waiting", wait_for=reason, state=usb_state, ts=int(time.time())))
        time.sleep(1)
        usb_state = get_usb_state()

    text = "iPhone не подключили кабелем" if reason == "cable" else "Не подтвердили доверие на iPhone"
    minutes = max(WAIT_DEVICE_TIMEOUT // 60, 1)
    print(f"[!] {text} за {minutes} мин")
    return dict(base, cmd_status="error", failed_step=reason, state=usb_state, ts=int(time.time()),
                cmd_error=f"{text} за {minutes} мин")


def handle_install(app_id, usb_state, base):
    """Выполняет команду установки и по ходу дела пишет статусы; возвращает финальный статус."""
    expected_filename = APP_IPA_MAP.get(app_id) or APP_FOLDERS.get(app_id) or app_id
    ipa_path = find_ipa_file(app_id)
    if not ipa_path:
        err_text = f"Файл {expected_filename}.ipa не найден в папке ipa"
        print(f"[!] {err_text}")
        return dict(base, cmd_status="error", failed_step="mac", cmd_error=err_text)

    if usb_state != "trusted":
        timeout_status = wait_for_device(base, usb_state)
        if timeout_status:
            return timeout_status
    base = dict(base, state="trusted", ts=int(time.time()))

    write_gist_status_retry(dict(base, cmd_status="installing"))
    print(f"[*] Устанавливаю {os.path.basename(ipa_path)}...")
    ok, msg = install_ipa_to_device(ipa_path)
    if ok:
        print(f"[+] Успешно установлено: {os.path.basename(ipa_path)}")
        return dict(base, cmd_status="installed", cmd_note=msg)
    print(f"[!] Ошибка установки: {msg}")
    failed_step = "cable" if "отключился" in msg else "install"
    return dict(base, cmd_status="error", failed_step=failed_step, cmd_error=msg, state="disconnected" if failed_step == "cable" else "trusted")


def main():
    global GIST_ID, GITHUB_TOKEN
    if "--check" in sys.argv:
        run_check()
        return

    GIST_ID, GITHUB_TOKEN = load_config()
    check_tools()
    os.makedirs(IPA_DIR, exist_ok=True)
    print(f"[*] Скрипт запущен. Папка для .ipa: {IPA_DIR}")
    report_ipa_files()

    status = {}
    last_usb_state = None
    last_heartbeat = 0
    processed_cmd_ids = set()

    try:
        while True:
            try:
                usb_state = get_usb_state()
                remote = read_gist_status()
            except GistError as e:
                if e.fatal:
                    raise
                print(f"[!] {e}")
                time.sleep(max(POLL_INTERVAL, e.retry_after))
                continue

            cmd = remote.get("cmd")
            cmd_id = remote.get("cmd_id")
            cmd_status = remote.get("cmd_status")
            app_id = remote.get("app_id")

            if cmd == "install_app" and cmd_id and cmd_status == "pending" and cmd_id not in processed_cmd_ids:
                processed_cmd_ids.add(cmd_id)
                print(f"[>] Получена команда установки: app_id={app_id} (cmd_id={cmd_id})")
                base = {"state": usb_state, "ts": int(time.time()), "cmd": cmd, "cmd_id": cmd_id, "app_id": app_id}
                status = handle_install(app_id, usb_state, base)
                write_gist_status_retry(status)
                last_heartbeat = time.time()
            else:
                state_changed = usb_state != last_usb_state
                heartbeat_due = time.time() - last_heartbeat >= HEARTBEAT_INTERVAL
                # отметка «Mac онлайн» пишется редко и не в ущерб установкам: изменений гиста всего 100 в час
                if state_changed or (heartbeat_due and heartbeat_allowed()):
                    if state_changed:
                        print(f"[*] Статус USB изменился: {last_usb_state} -> {usb_state}")
                    status.update({"state": usb_state, "ts": int(time.time())})
                    try:
                        write_gist_status(status)
                        last_heartbeat = time.time()
                    except GistError as e:
                        if e.fatal:
                            raise
                        print(f"[!] {e}")

            last_usb_state = usb_state
            time.sleep(POLL_INTERVAL)
    except KeyboardInterrupt:
        print("\n[*] Остановлено")
        try:  # сообщаем сайту, что Mac больше не в сети
            write_gist_status(dict(status, state="offline", ts=int(time.time())))
        except GistError:
            pass


def run_check():
    global GIST_ID, GITHUB_TOKEN
    GIST_ID, GITHUB_TOKEN = load_config()
    ok = True

    missing = [t for t in TOOLS if shutil.which(t) is None]
    if missing:
        ok = False
        print(f"[!] Не найдены программы: {', '.join(missing)} — поставить командой `{BREW_CMD}`")
    else:
        devices = list_devices()
        print(f"[+] Программы для работы с iPhone найдены; по кабелю подключено устройств: {len(devices)}")
        print("[*] ideviceinstaller: синтаксис " + ("install PATH (новая версия)" if detect_installer_style() == "command" else "-i PATH (старая версия)"))
        if devices:
            print(f"    Состояние: {get_usb_state()}")

    os.makedirs(IPA_DIR, exist_ok=True)
    print(f"[*] Приложений в каталоге: {len(APP_FOLDERS)}")
    report_ipa_files()

    try:
        remote = read_gist_status()
        print("[+] Гист читается. Последняя команда:",
              json.dumps({k: remote.get(k) for k in ("cmd", "app_id", "cmd_status")}, ensure_ascii=False))
        stamp = int(time.time())
        write_gist_status(dict(remote, state=remote.get("state", "unknown"), ts=stamp))
        print("[+] Запись в гист работает" if read_gist_status().get("ts") == stamp else "[!] Запись в гист не подтвердилась")
        ok = ok and read_gist_status().get("ts") == stamp
    except GistError as e:
        ok = False
        print(f"[!] {e}")

    print("[+] Настройка в порядке — можно запускать скрипт" if ok else "[!] Есть проблемы — разберитесь с пунктами выше")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[*] Остановлено")
    except GistError as e:
        if not e.fatal:
            raise
        sys.exit(f"[!] {e}")
