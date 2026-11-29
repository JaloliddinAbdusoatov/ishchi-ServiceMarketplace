# Windows operatori uchun production runbook

Bu buyruqlar keyingi, alohida tasdiqlangan oynalar uchun. Har bosqich tugagach dalil va exit code yoziladi. Kutilmagan target, ortiqcha mavjud volume yoki tekshiruv xatosida to‘xtang. PowerShell 7.3+ misollari.

## 1. Manbani va bo‘sh portni tekshirish

```powershell
Set-Location D:\Project\ishchi
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$py = '.\backend\.venv\Scripts\python.exe'
$ssl = 'C:\Program Files\Git\usr\bin\openssl.exe'
& $py deploy/production_preflight.py
& $py deploy/scan_secrets.py
Get-Service cloudflared
docker --context desktop-linux ps -a --filter label=com.docker.compose.project=ishchi-production
docker --context desktop-linux volume ls --filter label=com.docker.compose.project=ishchi-production
docker --context desktop-linux network ls --filter label=com.docker.compose.project=ishchi-production
```

Birinchi o‘rnatishda mavjud production resursi chiqsa, egaligi aniqlanmaguncha davom etmang. Barcha Docker network/volume nomlarini ham tekshiring. Bir xil nomdagi qo‘lda yaratilgan resursda Compose label bo‘lmasligi mumkin. Hisobotdagi 8443 holati faqat tekshiruv vaqtiga tegishli.

## 2. Alohida host va secret tasdig‘idan so‘ng

Connector peer manzilini aynan shu Docker Desktop yo‘lida, alohida sinov originida o‘lchang. Yangi private papkalarni faqat owner va SYSTEM o‘qiy olsin. Secret generator mavjud katalog ustiga yozmaydi.

```powershell
$peer = Read-Host 'Sinovda tasdiqlangan yagona connector peer IP'
& $py deploy/production_secrets.py init --observed-peer $peer
```

Tashqi PKI orqali postgres-production, redis-production va emotionflow.uz uchun DNS SAN va serverAuth bilan leaf sertifikat oling. `postgres.crt/.key`, `redis.crt/.key`, `tls.crt/.key`, `postgres-ca.pem`, `redis-ca.pem`, `origin-ca.pem` fayllarini secrets katalogiga o‘rnating. Tegishli to‘liq chainni taqdim eting. CA kalitlari alohida saqlanadi. Owner alohida kompyuterda approval signer va age recovery identity yaratadi. Laptopga faqat `owner.pem`, tasdiqlangan image jufti yozilgan `release` va backup uchun ochiq `backup-recipient` yetkaziladi. Recovery identity hamda manifest HMAC kalitining recovery nusxasi off-device saqlanadi. Tasdiq namunasi va rotatsiya tartibi PRODUCTION_APPROVAL_SCOPES.md da.

```powershell
$s = 'D:\Ishchi-production-secrets'
& $py deploy/production_secrets.py validate --openssl $ssl
# release.env ni deploy/.env.example asosida ikkala immutable registry digesti bilan tayyorlang.
& $py deploy/production_preflight.py --release
$dc = @('--context','desktop-linux','compose','--project-name','ishchi-production','--env-file',"$s\release.env",'-f','deploy/compose.production.yml')
docker @dc config --quiet
```

Registry provenance va image imzolarini owner tasdiqlagan siyosat bilan tekshiring. Izolyatsiyalangan rehearsal paytida aynan shu Windows ACL/bind-mount mexanizmida backend 10001, gateway 101 va DB/Redis service UIDlari kerakli secretlarni o‘qishi, yozolmasligi va boshqa service kalitlarini ko‘rmasligini tekshiring. Docker Desktop fayl mountlarida UID/mode deklaratsiyasi Windows ACL dalili bo‘la olmaydi. Jarayon stdout’ga secret chiqarmasin. Masalan runtime uchun:

```powershell
docker @dc run --rm --no-deps --entrypoint sh backend -ec 'test -r /run/secrets/db-password && test ! -w /run/secrets/db-password && test ! -e /run/secrets/migration_password && test ! -e /run/secrets/pg_key'
```

## 3. Faqat yangi infrastructure uchun ruxsatdan so‘ng

```powershell
docker @dc up -d --no-build postgres-production redis-production
docker @dc ps
docker @dc exec -T -u postgres postgres-production psql -X -v ON_ERROR_STOP=1 -U postgres -d ishchi_marketplace_production -f /config/provision.sql
docker @dc exec -it -u postgres postgres-production psql -X -U postgres -d ishchi_marketplace_production
```

Oxirgi interaktiv psql sessiyasida `\password ishchi_prod_app`, `\password ishchi_prod_migrator` va `\password ishchi_prod_backup` orqali mos tashqi credentialni xavfsiz kiriting. Migratorga aynan tasdiqlangan UTC tugash muddatini `ALTER ROLE ishchi_prod_migrator VALID UNTIL '<approved UTC timestamp>'` bilan o‘rnating. `\q` orqali chiqing. Bootstrap TCP orqali kiritilmaydi. Yangi clusterda application jadvallari yo‘qligini katalog bilan tasdiqlang. TLS SAN xatosi, ishonchsiz CA, plaintext, Redis anonymous va taqiqlangan ACL buyruqlarining rad etilishini rehearsal muhitida tekshiring.

## 4. Migratsiya va grant uchun alohida oyna

Owner imzolagan migration juftini aynan migration-approval papkasiga joylashtiring. Source hash, butun 54 tugunli graph va pre-change checkpointni tekshiring. Birinchi o‘rnatishda bo‘sh baza dalili va qayta yaratish rejasi tasdiqlansin. Yangilanishda writerlarni yopib, yangidan tekshirilgan DB/media checkpoint oling. Shu loyiha uchun bitta operator ishlasin.

```powershell
docker @dc --profile operator run --rm --no-deps migrate python manage.py migrate --plan
docker @dc --profile operator run --rm --no-deps migrate
docker @dc exec -T -u postgres postgres-production psql -X -U postgres -d ishchi_marketplace_production -f /config/grants.sql
docker @dc exec -T -u postgres postgres-production psql -X -U postgres -d ishchi_marketplace_production -f /config/verify.sql
```

Migration ticketni olib qo‘ying va migrator loginini yoping. Yangi oynada qayta ochish alohida credential ruxsatiga kiradi. Faqat ishlab chiqarish runtime ticketini runtime-approval ichiga o‘rnating. Static volume eski release’dan qolgan bo‘lsa, yangi release static fayllarini alohida tekshirilgan bosqichda yangilang.

## 5. Origin va keyin ommaviy trafik

```powershell
docker @dc up -d --no-build backend gateway
docker @dc ps
docker @dc exec -T backend python -m config.container_health
docker @dc exec -T backend python -c "import urllib.request as u; r=u.Request('http://127.0.0.1:8000/api/v1/health/ready/',headers={'Host':'emotionflow.uz','X-Forwarded-Proto':'https'}); print(u.urlopen(r,timeout=8).status)"
```

Ikkala servis healthy, readiness 200 va himoyalangan fayl yo‘llari rad etilgan bo‘lsin. Dashboard’da admin uchun Access/MFA va host/path chegarasini avval sozlang. Keyin alohida cutover ruxsati bilan deployment planidagi yangi tunnel route, SNI, CA va private Host override’ni qo‘llang. Connector yoki edge’da maxfiy origin Hostni logga chiqarmang. Ikki mijoz bilan limitlarni, anon admin denialni, redirectlarni, same-origin REST va TLSni sinang. Test subdomen ishlashini qayta tekshiring. Har qanday xatoda rollback rejasiga o‘ting.

## 6. Backup va drill

Owner `D:\Ishchi-production-backups` uchun yangi private katalog va off-device manzilni tayyorlaydi. Har qanday backup uchun alohida backup ticket va texnik xizmat oynasi kerak. Barcha writer va operatorlar to‘xtatiladi; yangi yozuvlar, media va erasure ledger bir checkpointga mosligi operator tomonidan tekshiriladi.

```powershell
$age = Read-Host 'Tekshirilgan age.exe mutlaq yo‘li'
docker @dc stop gateway backend
& $py deploy/production_backup.py backup --age $age --openssl $ssl
$checkpoint = Read-Host 'Muvaffaqiyatli checkpoint ID'
& $py deploy/production_backup.py verify $checkpoint
docker @dc up -d --no-build backend gateway
& $py deploy/production_backup.py restore-plan $checkpoint --offline-identity-path X:\recovery\age-identity
```

Agar backup muvaffaqiyatsiz bo‘lsa, incomplete papka arxiv sifatida ishlatilmaydi. Operator xatoni qayd qiladi, avvalgi checkpointni saqlaydi va amaldagi runtime tasdig‘i bo‘lsa xizmatni qayta tiklaydi. Yangi scheduled task o‘rnatish ushbu jarayonga kirmaydi.
