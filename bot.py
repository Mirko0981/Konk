"""PRO KONKURS BOT — aiogram 3 + MongoDB + Render webhook."""
import os, asyncio, logging, secrets
from datetime import datetime, timezone
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram import BaseMiddleware
from aiogram.types import (Message, CallbackQuery, Update, ChatJoinRequest,
    MessageReactionCountUpdated, KeyboardButton)
from aiogram.filters import CommandStart, Command
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
from bson import ObjectId

load_dotenv()
TOKEN=os.getenv('BOT_TOKEN','').strip()
MONGO_URI=os.getenv('MONGO_URI','').strip()
DB_NAME=os.getenv('DB_NAME','pro_konkurs').strip() or 'pro_konkurs'
ADMIN_IDS={int(x.strip()) for x in os.getenv('ADMIN_IDS','').split(',') if x.strip().isdigit()}
# Render'da WEBHOOK_BASE sifatida servisning to'liq https URL manzili beriladi.
WEBHOOK_BASE=os.getenv('WEBHOOK_BASE','').strip().rstrip('/')
WEBHOOK_PATH='/telegram/webhook'
PORT=int(os.getenv('PORT','10000'))
if not TOKEN or not MONGO_URI:
    raise RuntimeError('BOT_TOKEN va MONGO_URI ENV qiymatlarini Render → Environment bo‘limiga kiriting.')
if not ADMIN_IDS:
    raise RuntimeError('ADMIN_IDS bo‘sh. Bosh admin Telegram ID raqamingizni kiriting.')
if not WEBHOOK_BASE.startswith('https://'):
    raise RuntimeError('WEBHOOK_BASE https:// bilan boshlanishi kerak. Masalan: https://bot-nomi.onrender.com')
logging.basicConfig(level=logging.INFO); log=logging.getLogger('pro-konkurs')
bot=Bot(TOKEN); dp=Dispatcher(); mongo=AsyncIOMotorClient(MONGO_URI); db=mongo[DB_NAME]
NOW=lambda: datetime.now(timezone.utc)
CANCEL='❌ Bekor qilish'
MAIN=['🎁 Konkurslar','👤 Profilim','👥 Referal tizimi','🏅 TOP reyting','⭐ Ball ishlash','📤 Post yuborish','🏆 G‘oliblar','📜 Qoidalar','☎️ Yordam']
ADMIN=['🎁 Konkurs yaratish','📋 Konkurslar','📝 Postlarni tekshirish','⭐ Ball boshqaruvi','📢 Kanallar','🎯 Vazifalar','👮 Admin qo‘shish','👥 Adminlar','❌ Adminni o‘chirish','🛡 Moderator qo‘shish','🛡 Moderatorlar','📊 Statistika','📣 Xabar yuborish','🏆 G‘oliblar','⬅️ Asosiy menyu']

def is_root(uid): return uid in ADMIN_IDS
async def role(uid):
    if is_root(uid): return 'root'
    x=await db.admins.find_one({'_id':uid}); return x.get('role') if x else None
async def is_staff(uid): return bool(await role(uid))
def main_kb(staff=False):
    k=ReplyKeyboardBuilder()
    for r in [MAIN[:2],MAIN[2:4],MAIN[4:6],MAIN[6:8],MAIN[8:]]: k.row(*[KeyboardButton(text=x) for x in r],width=2)
    if staff:k.row(KeyboardButton(text='⚙️ Admin panel'))
    k.row(KeyboardButton(text=CANCEL))
    return k.as_markup(resize_keyboard=True)
def admin_kb():
    k=ReplyKeyboardBuilder()
    rows=[ADMIN[:2],ADMIN[2:4],ADMIN[4:6],ADMIN[6:8],ADMIN[8:10],ADMIN[10:12],ADMIN[12:14],ADMIN[14:]]
    for r in rows:k.row(*[KeyboardButton(text=x) for x in r],width=2)
    k.row(KeyboardButton(text=CANCEL))
    return k.as_markup(resize_keyboard=True)
def ikb(rows):
    k=InlineKeyboardBuilder()
    for text,cb in rows:k.button(text=text,callback_data=cb)
    k.adjust(1);return k.as_markup()
async def setstate(uid,state,**data): await db.states.update_one({'_id':uid},{'$set':{'state':state,**data}},upsert=True)
async def getstate(uid): return await db.states.find_one({'_id':uid}) or {}
async def clearstate(uid): await db.states.delete_one({'_id':uid})

class CancelOnNavigationMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        # Any menu navigation or inline action interrupts the pending multi-step flow.
        uid=getattr(getattr(event,'from_user',None),'id',None)
        if uid:
            if isinstance(event, Message):
                value=(event.text or '').strip()
                if value in MAIN or value in ADMIN or value in (CANCEL,'⚙️ Admin panel','⬅️ Asosiy menyu') or value.startswith('/'):
                    await clearstate(uid)
            elif isinstance(event, CallbackQuery):
                await clearstate(uid)
        return await handler(event,data)

dp.message.outer_middleware(CancelOnNavigationMiddleware())
dp.callback_query.outer_middleware(CancelOnNavigationMiddleware())
async def user_touch(u,ref=None):
    await db.users.update_one({'_id':u.id},{'$set':{'name':u.full_name,'username':u.username,'last_seen':NOW()},'$setOnInsert':{'created_at':NOW(),'admin_points':0}},upsert=True)
    if ref and ref!=u.id:
        exists=await db.referrals.find_one({'invited_id':u.id})
        if not exists:
            await db.referrals.insert_one({'inviter_id':ref,'invited_id':u.id,'created_at':NOW(),'verified':False})
async def active_contests(): return await db.contests.find({'status':'active'}).sort('created_at',-1).to_list(100)
async def check_required(uid,contest=None):
    query={'enabled':True}
    if contest: query['$or']=[{'contest_id':str(contest['_id'])},{'contest_id':None}]
    channels=await db.channels.find(query).to_list(100)
    missing=[]
    for ch in channels:
        try:
            member=await bot.get_chat_member(ch['chat_id'],uid)
            if member.status in ('left','kicked'): missing.append(ch)
        except Exception: missing.append(ch)
    return missing
async def grant_points(contest_id,uid,amount,kind,actor=None,reason=''):
    key={'contest_id':str(contest_id),'user_id':int(uid)}
    await db.participants.update_one(key,{'$setOnInsert':{'points':0,'joined_at':NOW()},'$inc':{'points':int(amount)}},upsert=True)
    await db.point_events.insert_one({'contest_id':str(contest_id),'user_id':int(uid),'amount':int(amount),'kind':kind,'actor':actor,'reason':reason,'created_at':NOW()})
async def contest_kb(c):
    return ikb([('✅ Konkursga qo‘shilish',f"join:{c['_id']}"),('🏅 Reyting',f"rating:{c['_id']}"),('🎯 Vazifalar',f"tasks:{c['_id']}")])

@dp.message(CommandStart())
async def start(m:Message):
    ref=None
    if m.text and len(m.text.split())>1:
        payload=m.text.split(maxsplit=1)[1]
        if payload.startswith('r'): 
            try: ref=int(payload[1:])
            except: pass
    await user_touch(m.from_user,ref)
    await m.answer('🏆 <b>PRO KONKURS</b>\n\nKonkurslarda qatnashing, post yuboring, vazifalarni bajaring va ball to‘plang!',reply_markup=main_kb(await is_staff(m.from_user.id)),parse_mode='HTML')

@dp.message(Command('admin'))
@dp.message(F.text=='⚙️ Admin panel')
async def admin_panel(m:Message):
    if not await is_staff(m.from_user.id):return await m.answer('⛔ Admin huquqi yo‘q.')
    await clearstate(m.from_user.id);await m.answer('⚙️ <b>PRO ADMIN PANEL</b>',reply_markup=admin_kb(),parse_mode='HTML')

@dp.message(F.text==CANCEL)
async def cancel_process(m:Message):
    await clearstate(m.from_user.id)
    await m.answer('❌ Joriy jarayon bekor qilindi. Menyudan yangi amalni tanlashingiz mumkin.',reply_markup=main_kb(await is_staff(m.from_user.id)))

@dp.message(F.text=='⬅️ Asosiy menyu')
async def back(m): await clearstate(m.from_user.id);await m.answer('Asosiy menyu',reply_markup=main_kb(await is_staff(m.from_user.id)))

@dp.message(F.text=='🎁 Konkurslar')
async def contests_menu(m):
    docs=await active_contests()
    if not docs:return await m.answer('Hozircha faol konkurs yo‘q.')
    await m.answer('🎁 <b>Faol konkurslar</b>',parse_mode='HTML')
    for c in docs:
        text=f"🏆 <b>{c['title']}</b>\n{c.get('description','')}\n🎁 Sovrin: {c.get('prize','Belgilanmagan')}"
        await m.answer(text,reply_markup=await contest_kb(c),parse_mode='HTML')

@dp.callback_query(F.data.startswith('join:'))
async def join(c:CallbackQuery):
    cid=c.data.split(':',1)[1];contest=await db.contests.find_one({'_id':ObjectId(cid),'status':'active'})
    if not contest:return await c.answer('Konkurs faol emas.',show_alert=True)
    missing=await check_required(c.from_user.id,contest)
    if missing:
        rows=[]
        for ch in missing:
            link=ch.get('invite_link') or ch.get('url')
            if link: rows.append((f"📢 {ch['title']}",f"noop:{cid}"))
        kb=InlineKeyboardBuilder()
        for ch in missing:
            link=ch.get('invite_link') or ch.get('url')
            if link: kb.button(text=f"📢 {ch['title']}",url=link)
        kb.button(text='🔄 Tekshirish',callback_data=f'check:{cid}');kb.adjust(1)
        return await c.message.answer('Konkursda qatnashish uchun quyidagi kanallarga qo‘shiling:',reply_markup=kb.as_markup())
    await db.participants.update_one({'contest_id':cid,'user_id':c.from_user.id},{'$setOnInsert':{'points':0,'joined_at':NOW()}},upsert=True)
    await db.users.update_one({'_id':c.from_user.id},{'$set':{'selected_contest':cid}},upsert=True)
    ref=await db.referrals.find_one({'invited_id':c.from_user.id,'verified':False})
    if ref:
        await db.referrals.update_one({'_id':ref['_id']},{'$set':{'verified':True}})
        for rc in await active_contests(): await grant_points(str(rc['_id']),ref['inviter_id'],int(rc.get('referral_points',10)),'referral',reason='Tasdiqlangan referal')
    await c.message.answer(f"✅ <b>{contest['title']}</b> konkursiga qo‘shildingiz!\nPost yuborish uchun shu botga matn, rasm yoki video yuboring.",parse_mode='HTML')
    await c.answer('Muvaffaqiyatli!')

@dp.callback_query(F.data.startswith('check:'))
async def check_join(c):
    cid=c.data.split(':',1)[1];contest=await db.contests.find_one({'_id':ObjectId(cid),'status':'active'})
    if not contest:return await c.answer('Konkurs tugagan.',show_alert=True)
    missing=await check_required(c.from_user.id,contest)
    if missing:return await c.answer('Hali barcha kanallarga qo‘shilmagansiz.',show_alert=True)
    await db.participants.update_one({'contest_id':cid,'user_id':c.from_user.id},{'$setOnInsert':{'points':0,'joined_at':NOW()}},upsert=True)
    await db.users.update_one({'_id':c.from_user.id},{'$set':{'selected_contest':cid}},upsert=True)
    await c.message.answer('✅ Obuna tekshirildi. Konkursga qo‘shildingiz!');await c.answer()

@dp.message(F.text=='👤 Profilim')
async def profile(m):
    uid=m.from_user.id;parts=await db.participants.find({'user_id':uid}).to_list(300);refs=await db.referrals.count_documents({'inviter_id':uid,'verified':True})
    total=sum(int(p.get('points',0)) for p in parts);wins=await db.winners.count_documents({'user_id':uid})
    text=f"👤 <b>{m.from_user.full_name}</b>\n🆔 <code>{uid}</code>\n⭐ Jami ball: <b>{total}</b>\n👥 Tasdiqlangan referallar: <b>{refs}</b>\n🎁 Faol konkurslar: <b>{len(parts)}</b>\n🏆 Yutuqlar: <b>{wins}</b>"
    await m.answer(text,parse_mode='HTML')

@dp.message(F.text=='👥 Referal tizimi')
async def referral(m):
    me=await bot.get_me();link=f"https://t.me/{me.username}?start=r{m.from_user.id}"
    count=await db.referrals.count_documents({'inviter_id':m.from_user.id,'verified':True})
    await m.answer(f"👥 <b>Sizning referal havolangiz</b>\n<code>{link}</code>\n\n✅ Tasdiqlangan takliflar: {count}\nDo‘stlaringiz botga kirib, konkurs shartlarini bajargach hisoblanadi.",parse_mode='HTML')

@dp.message(F.text=='🏅 TOP reyting')
async def ratings_menu(m):
    docs=await active_contests()
    if not docs:return await m.answer('Faol konkurs yo‘q. Tugagan konkurslar reytingi yopiladi.')
    kb=InlineKeyboardBuilder()
    for c in docs:kb.button(text=f"🏅 {c['title']}",callback_data=f"rating:{c['_id']}")
    kb.adjust(1);await m.answer('Reytingini ko‘rish uchun faol konkursni tanlang:',reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('rating:'))
async def rating(c):
    cid=c.data.split(':',1)[1];contest=await db.contests.find_one({'_id':ObjectId(cid),'status':'active'})
    if not contest:return await c.answer('Bu konkurs yakunlangan.',show_alert=True)
    rows=await db.participants.find({'contest_id':cid}).sort([('points',-1),('joined_at',1)]).to_list(50)
    out=[f"🏆 <b>{contest['title']}</b> reytingi\n"]
    for i,p in enumerate(rows,1):
        u=await db.users.find_one({'_id':p['user_id']}) or {};name=u.get('name') or str(p['user_id'])
        out.append(f"{i}. {name} — <b>{p.get('points',0)}</b> ball")
    await c.message.answer('\n'.join(out) if rows else 'Hali ishtirokchilar yo‘q.',parse_mode='HTML');await c.answer()

@dp.message(F.text=='📤 Post yuborish')
async def choose_post_contest(m):
    parts=await db.participants.find({'user_id':m.from_user.id}).to_list(100)
    if not parts:return await m.answer('Avval konkursga qo‘shiling.')
    kb=InlineKeyboardBuilder()
    for p in parts:
        co=await db.contests.find_one({'_id':ObjectId(p['contest_id']),'status':'active'})
        if co:kb.button(text=f"📤 {co['title']}",callback_data=f"postselect:{p['contest_id']}")
    kb.adjust(1);return await m.answer('Post yuboriladigan konkursni tanlang:',reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('postselect:'))
async def select_post_contest(c):
    cid=c.data.split(':',1)[1]
    p=await db.participants.find_one({'contest_id':cid,'user_id':c.from_user.id})
    co=await db.contests.find_one({'_id':ObjectId(cid),'status':'active'})
    if not p or not co:return await c.answer('Konkurs faol emas yoki siz qatnashmaysiz.',show_alert=True)
    await db.users.update_one({'_id':c.from_user.id},{'$set':{'selected_contest':cid}},upsert=True)
    await c.message.answer(f"📤 <b>{co['title']}</b> uchun postingizni yuboring. Moderator tekshiradi.",parse_mode='HTML');await c.answer()

@dp.message(F.text=='⭐ Ball ishlash')
async def earn(m):
    docs=await active_contests()
    if not docs:return await m.answer('Hozircha faol konkurs yo‘q.')
    for co in docs:
        tasks=await db.tasks.find({'contest_id':str(co['_id']),'enabled':True}).to_list(50)
        lines=[f"🎯 <b>{co['title']}</b>"]
        for t in tasks:lines.append(f"• {t['title']} — +{t['points']} ball\n{t.get('description','')}")
        await m.answer('\n'.join(lines),parse_mode='HTML')

@dp.callback_query(F.data.startswith('tasks:'))
async def tasks_for_contest(c):
    cid=c.data.split(':',1)[1];ts=await db.tasks.find({'contest_id':cid,'enabled':True}).to_list(50)
    if not ts:return await c.answer('Hozircha vazifa yo‘q.',show_alert=True)
    for t in ts:
        kb=InlineKeyboardBuilder()
        if t.get('url'):kb.button(text='🔗 Vazifani ochish',url=t['url'])
        kb.button(text='📨 Bajarildi deb yuborish',callback_data=f"taskdone:{t['_id']}");kb.adjust(1)
        await c.message.answer(f"🎯 <b>{t['title']}</b>\n{t.get('description','')}\n⭐ +{t['points']} ball",reply_markup=kb.as_markup(),parse_mode='HTML')
    await c.answer()

@dp.callback_query(F.data.startswith('taskdone:'))
async def task_done(c):
    tid=c.data.split(':',1)[1];t=await db.tasks.find_one({'_id':ObjectId(tid),'enabled':True})
    if not t:return await c.answer('Vazifa topilmadi.',show_alert=True)
    await db.task_submissions.update_one({'task_id':tid,'user_id':c.from_user.id},{'$setOnInsert':{'task_id':tid,'user_id':c.from_user.id,'status':'pending','created_at':NOW()}},upsert=True)
    await c.answer('Moderator tekshiruviga yuborildi.')
    await c.message.answer('📨 Vazifangiz tekshiruvga yuborildi.')

@dp.message(F.text=='🏆 G‘oliblar')
async def winners(m):
    docs=await db.contests.find({'status':'finished'}).sort('ended_at',-1).to_list(20)
    if not docs:return await m.answer('Hozircha yakunlangan konkurs yo‘q.')
    for co in docs:
        ws=await db.winners.find({'contest_id':str(co['_id'])}).to_list(20)
        lines=[f"🏆 <b>{co['title']}</b>"]
        for w in ws:lines.append(f"🥇 {w.get('name',w['user_id'])} — {w.get('points',0)} ball")
        await m.answer('\n'.join(lines),parse_mode='HTML')

@dp.message(F.text=='📜 Qoidalar')
async def rules(m):await m.answer('📜 Konkurs qoidalari:\n• Bir foydalanuvchi bir konkursda bir marta qatnashadi.\n• Soxta faollik va takroriy hisoblash taqiqlanadi.\n• Postlar moderator tasdig‘idan o‘tadi.\n• Stars ixtiyoriy; qatnashish uchun to‘lov shart emas.')
@dp.message(F.text=='☎️ Yordam')
async def help_user(m):await m.answer('☎️ Yordam uchun bot administratoriga murojaat qiling.')

# Admin actions
@dp.message(F.text=='🎁 Konkurs yaratish')
async def create_start(m):
    if not await is_staff(m.from_user.id):return
    await setstate(m.from_user.id,'contest_title');await m.answer('Yangi konkurs nomini yuboring:')
@dp.message(F.text=='📋 Konkurslar')
async def list_contests(m):
    if not await is_staff(m.from_user.id):return
    docs=await db.contests.find({}).sort('created_at',-1).to_list(100)
    if not docs:return await m.answer('Konkurslar yo‘q.')
    for co in docs:
        kb=InlineKeyboardBuilder()
        if co['status']=='active':kb.button(text='🏁 Yakunlash',callback_data=f"finish:{co['_id']}")
        kb.adjust(1);await m.answer(f"<b>{co['title']}</b>\nHolat: {co['status']}\nID: <code>{co['_id']}</code>",reply_markup=kb.as_markup(),parse_mode='HTML')

@dp.callback_query(F.data.startswith('finish:'))
async def finish_contest(c):
    if not await is_staff(c.from_user.id):return await c.answer('Ruxsat yo‘q.',show_alert=True)
    cid=c.data.split(':',1)[1];co=await db.contests.find_one({'_id':ObjectId(cid),'status':'active'})
    if not co:return await c.answer('Konkurs topilmadi.',show_alert=True)
    top=await db.participants.find({'contest_id':cid}).sort('points',-1).limit(int(co.get('winner_count',3))).to_list(20)
    for p in top:
        u=await db.users.find_one({'_id':p['user_id']}) or {}
        await db.winners.update_one({'contest_id':cid,'user_id':p['user_id']},{'$set':{'name':u.get('name',str(p['user_id'])),'points':p.get('points',0)}},upsert=True)
    await db.contests.update_one({'_id':ObjectId(cid)},{'$set':{'status':'finished','ended_at':NOW(),'ended_by':c.from_user.id}})
    await c.message.edit_text(f"🏁 Konkurs yakunlandi. {len(top)} ta g‘olib arxivga saqlandi.");await c.answer()

@dp.message(F.text=='👮 Admin qo‘shish')
async def add_admin(m):
    if not is_root(m.from_user.id):return await m.answer('Faqat .env dagi bosh admin admin qo‘sha oladi.')
    await setstate(m.from_user.id,'add_admin');await m.answer('Yangi admin Telegram ID raqamini yuboring:')
@dp.message(F.text=='❌ Adminni o‘chirish')
async def remove_admin(m):
    if not is_root(m.from_user.id):return await m.answer('Faqat bosh admin.')
    await setstate(m.from_user.id,'remove_admin');await m.answer('O‘chiriladigan admin ID:')
@dp.message(F.text=='👥 Adminlar')
async def admins_list(m):
    if not await is_staff(m.from_user.id):return
    docs=await db.admins.find({}).to_list(200);lines=[f"• <code>{x['_id']}</code> — {x.get('role','admin')}" for x in docs]
    lines += [f"• <code>{x}</code> — bosh admin (.env)" for x in sorted(ADMIN_IDS)]
    await m.answer('👮 <b>Adminlar</b>\n'+('\n'.join(lines) or 'Qo‘shimcha admin yo‘q.'),parse_mode='HTML')
@dp.message(F.text=='🛡 Moderator qo‘shish')
async def add_moderator(m):
    if not is_root(m.from_user.id):return await m.answer('Faqat bosh admin moderator tayinlaydi.')
    await setstate(m.from_user.id,'add_moderator');await m.answer('Moderator Telegram ID raqamini yuboring:')
@dp.message(F.text=='🛡 Moderatorlar')
async def moderators(m):
    if not await is_staff(m.from_user.id):return
    docs=await db.admins.find({'role':'moderator'}).to_list(200)
    await m.answer('🛡 Moderatorlar:\n'+('\n'.join(str(x['_id']) for x in docs) or 'Moderator yo‘q.')+'\nModerator tayinlash uchun admin qo‘shish bo‘limidan keyingi versiyada rol tanlanadi.')
@dp.message(F.text=='📢 Kanallar')
async def channel_menu(m):
    if not await is_staff(m.from_user.id):return
    await setstate(m.from_user.id,'add_channel');await m.answer('Kanalni quyidagi ko‘rinishda yuboring:\n`chat_id | nomi | havola | contest_id`\nUmumiy kanal uchun contest_id o‘rniga `all` yozing. Bot kanalda admin bo‘lishi shart.',parse_mode='Markdown')
@dp.message(F.text=='🎯 Vazifalar')
async def task_menu(m):
    if not await is_staff(m.from_user.id):return
    await setstate(m.from_user.id,'add_task');await m.answer('Vazifani yuboring:\n`contest_id | nomi | ball | havola | tavsif`')
@dp.message(F.text=='⭐ Ball boshqaruvi')
async def score_menu(m):
    if not await is_staff(m.from_user.id):return
    await setstate(m.from_user.id,'score_contest');await m.answer('Konkurs ID ni yuboring (Admin panel → Konkurslar).')
@dp.message(F.text=='📝 Postlarni tekshirish')
async def pending_posts(m):
    if not await is_staff(m.from_user.id):return
    docs=await db.posts.find({'status':'pending'}).sort('created_at',1).limit(20).to_list(20)
    if not docs:return await m.answer('Tekshirish uchun post yo‘q.')
    for p in docs:
        kb=InlineKeyboardBuilder();kb.button(text='✅ Tasdiqlash',callback_data=f"approve:{p['_id']}");kb.button(text='❌ Rad etish',callback_data=f"reject:{p['_id']}");kb.adjust(2)
        try: await bot.copy_message(m.chat.id,p['source_chat_id'],p['source_message_id'],reply_markup=kb.as_markup())
        except: await m.answer(f"Post {p['_id']} | user {p['user_id']} | {p.get('kind')}",reply_markup=kb.as_markup())
    subs=await db.task_submissions.find({'status':'pending'}).sort('created_at',1).limit(20).to_list(20)
    for sub in subs:
        task=await db.tasks.find_one({'_id':ObjectId(sub['task_id'])})
        if not task: continue
        kb=InlineKeyboardBuilder();kb.button(text='✅ Tasdiqlash',callback_data=f"taskapprove:{sub['_id']}");kb.button(text='❌ Rad etish',callback_data=f"taskreject:{sub['_id']}");kb.adjust(2)
        await m.answer(f"🎯 Vazifa: {task['title']}\nFoydalanuvchi: <code>{sub['user_id']}</code>\nBall: {task['points']}",reply_markup=kb.as_markup(),parse_mode='HTML')
@dp.message(F.text=='📊 Statistika')
async def stats(m):
    if not await is_staff(m.from_user.id):return
    await m.answer(f"📊 <b>Statistika</b>\nFoydalanuvchilar: {await db.users.count_documents({})}\nKonkurslar: {await db.contests.count_documents({})}\nFaol konkurslar: {await db.contests.count_documents({'status':'active'})}\nPostlar: {await db.posts.count_documents({})}\nReferallar: {await db.referrals.count_documents({'verified':True})}",parse_mode='HTML')
@dp.message(F.text=='📣 Xabar yuborish')
async def broadcast_start(m):
    if not is_root(m.from_user.id):return await m.answer('Faqat bosh admin.')
    await setstate(m.from_user.id,'broadcast');await m.answer('Barcha foydalanuvchilarga yuboriladigan xabarni yuboring:')

@dp.callback_query(F.data.startswith(('approve:','reject:')))
async def moderate(c):
    if not await is_staff(c.from_user.id):return await c.answer('Ruxsat yo‘q.',show_alert=True)
    action,pid=c.data.split(':',1);p=await db.posts.find_one({'_id':ObjectId(pid),'status':'pending'})
    if not p:return await c.answer('Post topilmadi.',show_alert=True)
    if action=='reject':
        await db.posts.update_one({'_id':p['_id']},{'$set':{'status':'rejected','reviewed_by':c.from_user.id}})
        await c.message.edit_reply_markup(reply_markup=None);await c.message.answer('❌ Post rad etildi.');return await c.answer()
    co=await db.contests.find_one({'_id':ObjectId(p['contest_id'])})
    channel=co.get('post_channel') if co else None
    if not channel:return await c.answer('Konkurs post kanali sozlanmagan.',show_alert=True)
    try:
        sent=await bot.copy_message(channel,p['source_chat_id'],p['source_message_id'])
        await db.posts.update_one({'_id':p['_id']},{'$set':{'status':'published','channel_message_id':sent.message_id,'channel_id':channel,'reviewed_by':c.from_user.id,'published_at':NOW()}})
        if int(co.get('post_points',0)):await grant_points(p['contest_id'],p['user_id'],int(co['post_points']),'post',c.from_user.id,'Post tasdiqlandi')
        await c.message.edit_reply_markup(reply_markup=None);await c.message.answer('✅ Post konkurs kanaliga joylandi.')
        try:await bot.send_message(p['user_id'],'✅ Postingiz konkurs kanaliga joylandi!')
        except:pass
    except Exception:log.exception('post publish error');await c.answer('Kanalga yuborilmadi. Bot adminligini tekshiring.',show_alert=True);return
    await c.answer()

@dp.callback_query(F.data.startswith(('taskapprove:','taskreject:')))
async def review_task(c):
    if not await is_staff(c.from_user.id): return await c.answer('Ruxsat yo‘q.',show_alert=True)
    action, sid = c.data.split(':',1)
    sub = await db.task_submissions.find_one({'_id':ObjectId(sid),'status':'pending'})
    if not sub: return await c.answer('Topshiriq topilmadi.',show_alert=True)
    task = await db.tasks.find_one({'_id':ObjectId(sub['task_id'])})
    if action == 'taskapprove' and task:
        await grant_points(task['contest_id'],sub['user_id'],int(task['points']),'task',c.from_user.id,task['title'])
        status='approved'; msg='✅ Vazifa tasdiqlandi, ball berildi.'
    else: status='rejected'; msg='❌ Vazifa rad etildi.'
    await db.task_submissions.update_one({'_id':sub['_id']},{'$set':{'status':status,'reviewed_by':c.from_user.id,'reviewed_at':NOW()}})
    await c.message.edit_reply_markup(reply_markup=None); await c.message.answer(msg); await c.answer()

# State handler: all multi-step admin inputs and participant posts
@dp.message(F.text)
async def text_states(m:Message):
    uid=m.from_user.id;st=await getstate(uid);state=st.get('state');txt=m.text.strip()
    if state and await is_staff(uid):
        if state in ('add_admin','remove_admin','add_moderator'):
            if not is_root(uid):return await m.answer('Faqat bosh admin.')
            if not txt.isdigit():return await m.answer('Faqat raqamli Telegram ID yuboring.')
            target=int(txt)
            if target in ADMIN_IDS:return await m.answer('Bu ID .env dagi bosh admin.')
            if state=='add_admin':await db.admins.update_one({'_id':target},{'$set':{'role':'admin','added_by':uid,'created_at':NOW()}},upsert=True);msg='✅ Admin qo‘shildi.'
            elif state=='add_moderator':await db.admins.update_one({'_id':target},{'$set':{'role':'moderator','added_by':uid,'created_at':NOW()}},upsert=True);msg='✅ Moderator qo‘shildi.'
            else:await db.admins.delete_one({'_id':target});msg='✅ Admin/moderator o‘chirildi.'
            await clearstate(uid);return await m.answer(msg)
        if state=='contest_title':await setstate(uid,'contest_description',title=txt);return await m.answer('Konkurs tavsifini yuboring (yo‘q bo‘lsa `-`):')
        if state=='contest_description':await setstate(uid,'contest_channel',description='' if txt=='-' else txt);return await m.answer('Postlar chiqadigan kanal ID sini yuboring (masalan -100123...). Bot kanalda admin bo‘lishi kerak.')
        if state=='contest_channel':
            if not txt.lstrip('-').isdigit():return await m.answer('Kanal ID raqamini yuboring.')
            await setstate(uid,'contest_prize',post_channel=int(txt));return await m.answer('Sovrin nomini yuboring:')
        if state=='contest_prize':await setstate(uid,'contest_winners',prize=txt);return await m.answer('G‘oliblar sonini yuboring (masalan 3):')
        if state=='contest_winners':
            if not txt.isdigit() or int(txt)<1:return await m.answer('Musbat son yuboring.')
            s=await getstate(uid);doc={'title':s['title'],'description':s.get('description',''),'post_channel':s['post_channel'],'prize':s['prize'],'winner_count':int(txt),'status':'active','created_by':uid,'created_at':NOW(),'post_points':0,'reaction_points':1,'stars_points':1,'referral_points':10}
            r=await db.contests.insert_one(doc);await clearstate(uid);return await m.answer(f"✅ Konkurs yaratildi!\n🏆 {doc['title']}\nID: <code>{r.inserted_id}</code>\nEndi kanalda botga admin huquqi berilganini tekshiring.",parse_mode='HTML')
        if state=='add_channel':
            parts=[x.strip() for x in txt.split('|')]
            if len(parts)<3:return await m.answer('Format: chat_id | nomi | havola | contest_id')
            try:chat=int(parts[0])
            except:return await m.answer('chat_id raqam bo‘lishi kerak.')
            contest_id=parts[3] if len(parts)>3 and parts[3]!='all' else None
            try:
                invite=await bot.create_chat_invite_link(chat,creates_join_request=True)
                link=invite.invite_link
            except Exception:link=parts[2]
            await db.channels.update_one({'chat_id':chat,'contest_id':contest_id},{'$set':{'title':parts[1],'url':parts[2],'invite_link':link,'enabled':True,'added_by':uid}},upsert=True)
            await clearstate(uid);return await m.answer('✅ Kanal saqlandi. Maxfiy kanal uchun bot admin va join requestlarni boshqarish huquqiga ega bo‘lsin.')
        if state=='add_task':
            p=[x.strip() for x in txt.split('|')]
            if len(p)<4:return await m.answer('Format: contest_id | nomi | ball | havola | tavsif')
            try:points=int(p[2]);co=await db.contests.find_one({'_id':ObjectId(p[0]),'status':'active'})
            except:co=None
            if not co or points<0:return await m.answer('Konkurs ID yoki ball noto‘g‘ri.')
            await db.tasks.insert_one({'contest_id':p[0],'title':p[1],'points':points,'url':p[3],'description':p[4] if len(p)>4 else '', 'enabled':True,'created_by':uid})
            await clearstate(uid);return await m.answer('✅ Vazifa qo‘shildi. Foydalanuvchi topshiriq bajarilganini yuborgach, moderator tasdiqlashi kerak.')
        if state=='score_contest':
            try:co=await db.contests.find_one({'_id':ObjectId(txt),'status':'active'})
            except:co=None
            if not co:return await m.answer('Faol konkurs ID sini yuboring.')
            await setstate(uid,'score_target',contest_id=txt);return await m.answer('Foydalanuvchi Telegram ID sini yuboring:')
        if state=='score_target':
            if not txt.isdigit():return await m.answer('Telegram ID raqami kerak.')
            await setstate(uid,'score_amount',target=int(txt));return await m.answer('Ball miqdorini yuboring. Ayirish uchun manfiy son kiriting:')
        if state=='score_amount':
            try:amount=int(txt)
            except:return await m.answer('Butun son yuboring.')
            await grant_points(st['contest_id'],st['target'],amount,'admin',uid,'Admin tomonidan berildi');await clearstate(uid);return await m.answer('✅ Ball yangilandi va tarixga yozildi.')
        if state=='broadcast':
            await clearstate(uid);users=await db.users.find({},projection={'_id':1}).to_list(10000);ok=0
            for u in users:
                try:await m.copy_to(u['_id']);ok+=1
                except:pass
            return await m.answer(f'📣 Xabar yuborildi: {ok}/{len(users)}')
    # Participant post routing
    if txt in MAIN or txt in ADMIN or txt=='⚙️ Admin panel':return
    usr=await db.users.find_one({'_id':uid}) or {}
    selected=usr.get('selected_contest')
    part=await db.participants.find_one({'user_id':uid,'contest_id':selected}) if selected else None
    if part:
        co=await db.contests.find_one({'_id':ObjectId(part['contest_id']),'status':'active'})
        if co:
            await db.posts.insert_one({'user_id':uid,'contest_id':part['contest_id'],'source_chat_id':m.chat.id,'source_message_id':m.message_id,'kind':'text','status':'pending','created_at':NOW()})
            return await m.answer('✅ Postingiz moderator tekshiruviga yuborildi.')

@dp.message(F.photo|F.video|F.document|F.animation|F.audio|F.voice|F.video_note)
async def media_posts(m:Message):
    usr=await db.users.find_one({'_id':m.from_user.id}) or {}
    selected=usr.get('selected_contest')
    part=await db.participants.find_one({'user_id':m.from_user.id,'contest_id':selected}) if selected else None
    if not part:return
    co=await db.contests.find_one({'_id':ObjectId(part['contest_id']),'status':'active'})
    if not co:return
    kind='media'
    await db.posts.insert_one({'user_id':m.from_user.id,'contest_id':part['contest_id'],'source_chat_id':m.chat.id,'source_message_id':m.message_id,'kind':kind,'status':'pending','created_at':NOW()})
    await m.answer('✅ Postingiz moderator tekshiruviga yuborildi.')

@dp.chat_join_request()
async def join_request(req:ChatJoinRequest):
    # Bot auto-approves only if this channel is configured as a required channel.
    ch=await db.channels.find_one({'chat_id':req.chat.id,'enabled':True})
    if not ch:return
    try:
        await bot.approve_chat_join_request(req.chat.id,req.from_user.id)
        await db.channel_members.update_one({'chat_id':req.chat.id,'user_id':req.from_user.id},{'$set':{'approved':True,'approved_at':NOW()}},upsert=True)
        try:await bot.send_message(req.from_user.id,f"✅ {ch.get('title','Kanal')} kanaliga so‘rovingiz tasdiqlandi.")
        except:pass
    except Exception:log.exception('join request approval failed')

@dp.message_reaction_count()
async def reaction_update(ev:MessageReactionCountUpdated):
    post=await db.posts.find_one({'channel_id':ev.chat.id,'channel_message_id':ev.message_id,'status':'published'})
    if not post:return
    regular=sum(int(x.total_count) for x in ev.reactions if getattr(x.reaction,'type','')!='paid')
    paid=sum(int(x.total_count) for x in ev.reactions if getattr(x.reaction,'type','')=='paid')
    co=await db.contests.find_one({'_id':ObjectId(post['contest_id'])})
    per=int(co.get('reaction_points',1)) if co else 1
    stars_per=int(co.get('stars_points',1)) if co else 1
    old_regular=int(post.get('reaction_count',0));old_paid=int(post.get('paid_reaction_count',0))
    delta=regular-old_regular;paid_delta=paid-old_paid
    await db.posts.update_one({'_id':post['_id']},{'$set':{'reaction_count':regular,'paid_reaction_count':paid}})
    if delta: await grant_points(post['contest_id'],post['user_id'],delta*per,'reaction',reason='Kanal post reaksiyalari')
    if paid_delta: await grant_points(post['contest_id'],post['user_id'],paid_delta*stars_per,'stars_reaction',reason='Telegram Stars reaksiyalari')


async def startup(app):
    # MongoDB ulanishini deploy boshidayoq tekshiramiz; xato bo'lsa logda aniq ko'rinadi.
    await mongo.admin.command('ping')
    # MongoDB users kolleksiyasida _id indeksi avtomatik yaratiladi va unique.
    # Uni qayta unique=True bilan yaratishga urinmaslik kerak.
    await db.participants.create_index([('contest_id',1),('user_id',1)],unique=True)
    await db.referrals.create_index('invited_id',unique=True);await db.task_submissions.create_index([('task_id',1),('user_id',1)],unique=True);await db.posts.create_index([('channel_id',1),('channel_message_id',1)])
    await bot.set_webhook(WEBHOOK_BASE+WEBHOOK_PATH,allowed_updates=dp.resolve_used_update_types())
    log.info('Bot started; webhook=%s',WEBHOOK_BASE+WEBHOOK_PATH)
async def cleanup(app):
    try: await bot.delete_webhook()
    except Exception: log.exception('Webhookni o‘chirishda xato')
    mongo.close();await bot.session.close()
async def webhook(request):
    try:
        update=Update.model_validate(await request.json(),context={'bot':bot});await dp.feed_update(bot,update);return web.Response(text='ok')
    except Exception:log.exception('webhook error');return web.Response(status=500,text='error')
async def health(request):return web.json_response({'status':'ok','service':'pro-konkurs'})
async def main():
    app=web.Application();app.router.add_post(WEBHOOK_PATH,webhook);app.router.add_get('/',health);app.router.add_get('/health',health)
    app.on_startup.append(startup);app.on_cleanup.append(cleanup);runner=web.AppRunner(app);await runner.setup();site=web.TCPSite(runner,'0.0.0.0',PORT);await site.start();log.info('Listening on %s',PORT);await asyncio.Event().wait()
if __name__=='__main__':asyncio.run(main())
