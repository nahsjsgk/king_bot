# KING Self-Bot (سورس کامل)

پکیج کامل و قابل ویرایش برای **سلف‌بات + بات مدیریتی** با برند **KING**.

این نسخه طبق درخواست شما تغییر داده شده:
- بخش‌های **ریپورتر**، **خرید الماس**، **گروه** و **کانفیگ** حذف شده‌اند.
- دکمه **چنل** به حالت «بزودی» گذاشته شده (تا وقتی لینک ندین).
- اسم سلف به **KING** تغییر کرده.
- برای پنل یک عکس اختصاصی KING طراحی شده (`assets/panel.jpg`).

## ساختار پروژه

```
KING-selfbot/
├── main.py           # نقطه ورود حالت عمومی (بات + اجرای سلف‌بات کاربران)
├── bot.py            # بات مدیریتی (aiogram) + لاگین سلف + هندلر پنل
├── userbot_instance.py # نمونه سلف‌بات برای هر کاربر (چندکاربره)
├── manager.py        # مدیر اجرای سشن‌های سلف فعال
├── panel.py          # ساختار منوی پنل KING (سکشن‌ها/زیرمنوها/تاگل‌ها)
├── config.py         # تنظیمات
├── db.py             # دیتابیس SQLite (کاربران/سشن‌ها/تنظیمات)
├── keyboards.py      # کیبوردهای بات مدیریتی
├── assets/
│   └── panel.jpg     # عکس پنل KING
├── PANEL_MAP.md      # نقشه کامل دکمه‌ها/زیرمنوهای پنل
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── deploy/aws-ec2.md
├── requirements.txt
└── README.md
```

## 1) حالت عمومی (پیشنهادی): `main.py`

این حالت بات مدیریتی را اجرا می‌کند و بعد از لاگین هر کاربر، سلف او را هم اجرا می‌کند.
بعد از ریستارت سرور، سشن‌های فعال دوباره لود می‌شوند.

```bash
pip install -r requirements.txt
cp .env.example .env
# .env را پر کنید
python main.py
```

## 2) بات مدیریتی (bot.py)

منوی فعلی:
- مدیریت سلف
- انقضا
- زیرمجموعه
- سلف بات چیست؟
- حساب کاربری
- چنل (بزودی)

### اجرا
```bash
pip install -r requirements.txt
export BOT_TOKEN="123456:ABC..."
python bot.py
```

تنظیمات مهم در `config.py`:
- `BOT_TOKEN`
- `BOT_USERNAME` (یوزرنیم بات بدون @) — برای باز شدن پنل از سلف‌بات
- `ADMIN_IDS`
- `CHANNEL_URL` (اگر خالی باشد دکمه چنل «بزودی» نشان می‌دهد)
- `PANEL_IMAGE_URL` (اختیاری) لینک مستقیم عکس پنل برای نمایش در inline panel

### مهم: فعال‌سازی Inline Mode
برای اینکه `.پنل` مثل سلف‌بات‌های واقعی با دکمه‌های شیشه‌ای کار کند:
1. در BotFather دستور `/setinline` را بزنید و برای بات فعال کنید.
2. `BOT_USERNAME` را در `config.py` تنظیم کنید.

پنل از طریق inline query بات ارسال می‌شود و کلیک دکمه‌ها هم توسط بات هندل می‌شود (سازگار با محدودیت تلگرام برای دکمه‌های inline).

## 3) پنل KING

منوی پنل (کامل):
- مدیریت اکانت (سکوت، قفل پیوی، سین خودکار، ذخیره پیام، پاکسازی، همیشه آنلاین، بلاک، دشمن/دوست، تایپینگ، آنتی لاگین، کپی پروفایل، ساعت اسم/بیو، ست اسم/بیو، عضویت اجباری پیوی، ایموجی پریمیوم، فضولها)
- بازی میوی (میوبات، میو/پیشی/ماهیگیری خودکار)
- خودکارها (منشی، منشی حرفه‌ای، پاسخ خودکار، تبچی، بنر، خودکار دلخواه، کامنت اول، ریکت)
- ابزارها (ماشین حساب، ویس، فونت، اسپم، آب و هوا، ارز، اطلاعات، IP، ایمیل فیک، کوتاه‌کننده لینک، QR، بکاپ، لوکیشن فیک، لینک‌یاب، گوگل/دیجی‌کالا، شزام/ویس‌به‌متن، تقلب)
- هوش مصنوعی (AI، تولید تصویر، ترجمه، OCR)
- دانلود و رسانه (آهنگ، استیکر، اینستا، یوتیوب، ویدیو مسیج/گیف، محتوا، لایو/ویس‌چت)
- گروه و چنل (تگ، آمار، رصد، منیجر گروه، سندر، چت‌های من)
- سلف (دستور زبانی، فیلتر کلمات، ایموجی پریمیوم چنل)

همه دکمه‌ها دارای callback و متن هستند (هیچ دکمه خالی نیست). وضعیت toggleها در SQLite ذخیره می‌شود.

## توسعه
- ساختار منو: `panel.py` (`SECTIONS` + `submenu_def`)
- هندلر دکمه‌های پنل: `bot.py` (بخش PANEL)
- دستورات سلف‌بات: `selfbot.py`
- برای واقعی کردن هر فیچر، لاجیک مربوطه را به هندلر/سرویس خودش وصل کنید.

## استقرار روی AWS (EC2)

این راهنما بات را به صورت سرویس همیشه‌روشن روی یک سرور EC2 اجرا می‌کند.

## گزینه A (ساده و پیشنهادی): Docker Compose روی EC2

### 1) ساخت EC2
- AMI: Ubuntu 22.04 / 24.04
- Instance type: `t3.micro` یا `t2.micro` (برای شروع کافی است)
- Security Group: outbound آزاد باشد. inbound فقط SSH (22) از IP خودتان.
- یک Key Pair بسازید.

### 2) نصب Docker
SSH بزنید به سرور:

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker $USER
# خروج و ورود مجدد
```

### 3) انتقال پروژه
روی سیستم خودتان:
```bash
scp -r KING-selfbot ubuntu@<EC2_PUBLIC_IP>:~/KING-selfbot
```

یا با git clone.

### 4) تنظیم env
```bash
cd ~/KING-selfbot
cp .env.example .env
nano .env
```

حداقل این‌ها را پر کنید:
- `BOT_TOKEN`
- `BOT_USERNAME`
- `ADMIN_IDS`
- `PANEL_IMAGE_URL` (اختیاری اما برای پنل عکس‌دار توصیه می‌شود)

### 5) اجرا
```bash
docker compose up -d --build
docker compose logs -f bot
```

بات باید روشن بماند (`restart: unless-stopped`).

> حالت پیش‌فرض `main.py` است (حالت عمومی): بات مدیریتی + اجرای سلف‌بات کاربران فعال بعد از ریستارت.

### 6) آپدیت
```bash
git pull   # یا کپی فایل جدید
docker compose up -d --build
```

## گزینه B: اجرای مستقیم با systemd (بدون Docker)

### 1) نصب پایتون
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

### 2) کپی پروژه و نصب
```bash
cd ~/KING-selfbot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
nano .env
```

### 3) ساخت سرویس systemd
فایل `/etc/systemd/system/king-bot.service`:

```ini
[Unit]
Description=KING Telegram Bot
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/ubuntu/KING-selfbot
EnvironmentFile=/home/ubuntu/KING-selfbot/.env
ExecStart=/home/ubuntu/KING-selfbot/.venv/bin/python bot.py
Restart=always
RestartSec=5
User=ubuntu

[Install]
WantedBy=multi-user.target
```

سپس:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now king-bot
sudo systemctl status king-bot
sudo journalctl -u king-bot -f
```

## نکات مهم AWS

- **پایداری DB:** در Docker با volume (`king_data`) ذخیره می‌شود. در systemd مسیر `DB_PATH` را روی دیسک پایدار بگذارید.
- **امنیت:** فایل `.env` را کامیت نکنید. توکن را فقط در env بگذارید.
- **Inline Mode:** در BotFather حتماً `/setinline` را فعال کنید.
- **سلف‌بات (selfbot.py):** سلف‌بات نیاز به session تلگرام دارد. برای اجرا روی سرور:
  1. یک بار لوکال لاگین کنید تا فایل session ساخته شود.
  2. فایل session را داخل volume امن منتقل کنید.
  3. سرویس `selfbot` در docker-compose با پروفایل `selfbot` آماده شده.
- **هزینه:** `t2.micro/t3.micro` برای بات polling سبک کافی است.
- **لاگ:** `docker compose logs -f` یا `journalctl -u king-bot -f`.

## گزینه C: AWS ECS/Fargate (پیشرفته‌تر)
برای مقیاس/مدیریت بالاتر می‌توانید از همین Docker image روی ECS Fargate استفاده کنید.
نیاز دارید:
- ECR برای push image
- Task Definition با env vars (بهتر: AWS Secrets Manager/SSM)
- EFS یا دیتابیس خارجی برای persistence (SQLite روی Fargate بدون EFS پایدار نمی‌ماند)


## نکته
این سورس کامل و قابل اجراست. برای production: فعال‌سازی inline mode بات، تنظیم BOT_USERNAME، و اتصال فیچرهای اجرایی (سین خودکار، ساعت اسم/بیو، دانلودرها، AI و ...) به API/سرویس‌های موردنظر.
