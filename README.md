# Установка приложений через Mac

Сайт: https://ishopdsn.github.io/Lite/

## Как это работает

Сайт отправляет команду в секретный GitHub Gist. На Mac работает скрипт `mac_usb_watcher.py`:
он видит команду, находит нужный `.ipa` в папке `ipa/` и ставит его на iPhone, подключённый кабелем.
Результат сайт показывает в окне установки.

## Настройка Mac (один раз)

1. Установите Homebrew, если его нет: https://brew.sh
2. Поставьте программы для работы с iPhone:

   ```
   brew install libimobiledevice ideviceinstaller
   ```

3. Скачайте репозиторий и положите файлы `.ipa` в папку `ipa`:

   ```
   git clone https://github.com/iShopDSN/Lite.git
   cd Lite
   ```

   Имя файла — `id приложения.ipa` (например `sber.ipa`) или название папки из каталога
   (например `Сбер 17.6.1.ipa`). Если файл назван иначе — впишите его в `APP_IPA_MAP` в начале скрипта.
   Список id — ниже.

4. Создайте токен GitHub: github.com/settings/tokens → **Generate new token (fine-grained)** →
   права только **Gists: Read and write**.
5. Рядом со скриптом создайте файл `mac_config.json`:

   ```json
   {"gist_id": "c92697b31e53faba30251cadca1f1038", "token": "ваш_токен"}
   ```

   Этот файл в репозиторий не попадает — он в `.gitignore`.

6. Проверьте настройку:

   ```
   python3 mac_usb_watcher.py --check
   ```

## Установка приложения

1. На Mac запустите `python3 mac_usb_watcher.py` и оставьте окно открытым.
2. Подключите iPhone кабелем и нажмите на телефоне «Доверять».
3. На телефоне откройте сайт → выберите приложение → «Установить» → один раз введите тот же токен →
   «Установить на iPhone».

## Важно про подпись IPA

- IPA из App Store, купленный под вашей учёткой, ставится, если на iPhone выполнен вход
  в App Store под той же учёткой. Если файл после скачивания изменён (расшифрован,
  перепакован с заменой файлов), iPhone его не примет.
- IPA с корпоративным сертификатом после установки требует доверия разработчику:
  Настройки → Основные → VPN и управление устройством.
- IPA с профилем ad hoc или разработчика ставится только на iPhone, чей UDID вписан в профиль.

Скрипт заранее останавливает только заведомо безнадёжные случаи (испорченный архив,
истёкший профиль, чужой UDID). Всё остальное решает сам iPhone — его ответ скрипт показывает.

## id приложений

```
advance           Advance                    vk_vodvore        ВКонтакте (Во дворе)
android_emu       Android emulator           vtb               ВТБ
happ_lite         Happ Lite                  gazprombank       Газпромбанк
otp_bank          OTP Bank                   domru             Дом.ру (Мой NTS)
premier           Premier                    ivi               Иви
rutube            Rutube                     max_new           Макс новый
rutube_studio     Rutube Studio (RStudio)    max_old           Макс старый
vk_mail           VK Почта                   mts_partner       МТС Партнёр
yandex_pay        Yandex Pay                 novikombank       Новикомбанк (LogistIn)
yota              Yota                       ok                Одноклассники
avito             Авито                      mailru            Почта Mail.ru
vk_video          ВК Видео                   sber              Сбер
vk_video_live     ВК Видео Live              sberzvuk          СберЗвук (Мой поток)
vk_messenger      ВК Мессенджер              sogaz             СОГАЗ
vk_music          ВК Музыка                  tbank             Т-Банк
vk                ВКонтакте                  tbank_biz         Т-Банк (Бизнес)
vk_vkusnyashka    ВКонтакте (Вкусняшка)      sber_smarthome    Умный дом Sber
                                             uchiru            Учи.Ру
```
