import asyncio, os, re, sys, io
from html import escape
from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from pyrogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from bot.keyboards import user as kb
from bot.keyboards.admin import broadcast_menu as broadcast_kb, main as admin_kb
from bot.utils.formatting import collection_text
from bot.utils.pagination import page_data
from bot.utils.time import now
import logging

log=logging.getLogger(__name__)
BOT_COMMANDS=(
 ('start','Start the bot, open main menu, or view a shared link'),
 ('checkin','Claim daily check-in tokens and streak bonus'),
 ('cancel','Cancel active payment upload or admin workflow'),
 ('admin','Open the admin control panel (Admins only)'),
 ('broadcast','Broadcast text, media, or collection to all users (Admin)'),
 ('newcollection','Add collection: Title | Category | Price | Desc (Admin)'),
 ('newbatchcollection','Import batch: Title | Cat | Price | FirstID | LastID (Admin)'),
 ('finishcollection','Finish and publish manual collection upload (Admin)'),
 ('listcollections','List recent 30 collections with IDs and status (Admin)'),
 ('newcategory','Create category: Name | Optional description (Admin)'),
 ('listcategories','List all categories with IDs and status (Admin)'),
 ('newshortener','Add shortener: Name|URL|Key|Domain|Reward|Cooldown (Admin)'),
 ('set','Update setting: /set key value (Admin)'),
 ('ban','Ban a user: /ban user_id [reason] (Admin)'),
 ('unban','Unban a user: /unban user_id (Admin)'),
 ('tokens','Adjust user tokens: /tokens user_id +/-amount (Admin)'),
 ('buttonstyles','Test Pyrofork button style compatibility (Admin)'),
 ('restart','Restart the bot process (Admin)'),
)
class AppService:
 def __init__(self,app,db,config,users,collections,tokens,rewards,shorteners,media,settings,storage): self.app,self.db,self.config,self.users,self.collections,self.tokens,self.rewards,self.shorteners,self.media,self.settings,self.storage=app,db,config,users,collections,tokens,rewards,shorteners,media,settings,storage
 async def admin_ok(self,id):
  return id in self.config.admin_ids or bool(await self.db.bot_admins.find_one({'telegram_id':id}))
 async def notify_admins(self,context,error,**details):
  """Send a concise, secret-free operational error report to each admin."""
  values='\n'.join(f'<b>{key}:</b> <code>{str(value)[:180]}</code>' for key,value in details.items() if value is not None)
  message=f'⚠️ <b>Bot error</b>\n<b>Where:</b> <code>{context}</code>\n<b>Error:</b> <code>{type(error).__name__}: {str(error)[:300]}</code>'
  if values:message+=f'\n{values}'
  added=await self.db.bot_admins.find({}).to_list(None)
  for admin_id in {*self.config.admin_ids,*(item['telegram_id'] for item in added)}:
   try:await self.app.send_message(admin_id,message)
   except Exception:log.exception('could not notify admin_id=%s about %s',admin_id,context)
 async def notify_new_user(self,user):
  username=f'@{user.username}' if user.username else '(no username)'
  message=f'🆕 <b>A new user started the bot</b>\nID: <code>{user.id}</code>\nUsername: {username}'
  added=await self.db.bot_admins.find({}).to_list(None)
  for admin_id in {*self.config.admin_ids,*(item['telegram_id'] for item in added)}:
   try: await self.app.send_message(admin_id,message)
   except Exception: log.exception('could not notify admin_id=%s about new user',admin_id)
 async def guarded(self,u):
  user,created=await self.users.ensure_with_created(u); s=await self.settings.get()
  return user, (user['is_banned'] or (s['maintenance_mode'] and not await self.admin_ok(u.id))), created
 async def edit(self,q,text,markup):
  try:
   if q.message.photo: await q.message.edit_caption(text,reply_markup=markup)
   else: await q.message.edit_text(text,reply_markup=markup)
  except Exception: await q.message.reply_text(text,reply_markup=markup)
 async def start(self,m):
  user,blocked,created=await self.guarded(m.from_user)
  if created:
   await self.notify_new_user(m.from_user)
  args=m.command[1] if len(m.command)>1 else ''
  if args.startswith('task_'):
   settings=await self.settings.get(); state,reward=await self.shorteners.verify(m.from_user.id,args[5:],settings)
   if state=='ok':
    updated=await self.db.users.find_one({'telegram_id':m.from_user.id})
    earned=await self.tokens.earned_today(m.from_user.id)
    limit=settings.get('daily_shortener_earning_limit',50)
    await m.reply_text(f'🎉 <b>Reward Credited</b>\n\n💰 +{reward} Tokens added to your wallet.\n🪙 Balance: {updated["balance"]} tokens\n📊 Today\'s Earnings: {earned}/{limit} tokens\n\nEnjoy your media stream!')
   else: await m.reply_text('🚫 Suspicious verification detected; your account was restricted.' if state=='banned' else '❌ This sponsor session is expired or unavailable.')
   return
  if args and not args.isdigit():
   collection=await self.collections.by_share_token(args)
   if collection:
    return await self.show_collection_message(m,user,collection)
  if blocked: await m.reply_text('🚫 Your account is currently restricted.' if user['is_banned'] else '🛠 Bot is currently under maintenance.');return
  if args.isdigit() and user.get('referred_by') is None:
   reward=(await self.settings.get())['referral_reward']; referrer_id=int(args)
   if await self.rewards.referral(m.from_user.id,referrer_id,reward):
    try:await self.app.send_message(referrer_id,f'🎉 <b>New Referral!</b>\n\nHey! {user["first_name"]} joined using your referral link.\n💰 +{reward} Tokens have been added to your wallet.')
    except Exception:log.exception('could not notify referrer_id=%s',referrer_id)
  await m.reply_text(await self.welcome(user),reply_markup=kb.menu())
 async def welcome(self,u):
  unlocked=await self.db.unlocked_collections.count_documents({'user_id':u['telegram_id']});saved=await self.db.saved_collections.count_documents({'user_id':u['telegram_id']})
  return f'🎀 <b>Welcome, {u["first_name"]}!</b>\n<blockquote><i>Your personal media lounge is ready.</i></blockquote>\n👛 <b>Token Balance:</b> <code>{u["balance"]}</code>\n📦 <b>Unlocked Collections:</b> {unlocked}\n🔖 <b>Saved Collections:</b> {saved}'
 async def checkin(self,m):
  u,blocked,_=await self.guarded(m.from_user)
  if blocked:return
  got=await self.rewards.checkin(u,await self.settings.get());await m.reply_text(f'🎁 <b>Check-in claimed!</b>\n<blockquote>💰 +{got[0]} Tokens\n🔥 <i>Streak: {got[1]} day(s)</i></blockquote>' if got else '⏳ <b>Already claimed today</b>\n<i>Come back tomorrow for your next reward.</i>')
 async def callback(self,q):
  u,blocked,_=await self.guarded(q.from_user)
  if blocked:await q.answer('Account unavailable.',show_alert=True);return
  p=q.data.split(':'); action=p[0]
  if action=='noop':return
  if action=='style': return await q.answer('Styled keyboard test button received.')
  if action=='menu': return await self.menu(q,p[1],u)
  if action=='nav':
   c=await self.collections.get(p[2]); n=await self.collections.adjacent(c,p[1]) if c else None
   if not n: await q.answer('You are already viewing the '+('oldest.' if p[1]=='prev' else 'latest.'),show_alert=True)
   else: await self.show_collection(q,u,n)
  elif action=='col': await self.collection_action(q,u,p)
  elif action=='cat':
   c=await self.collections.latest(p[1]); await self.show_collection(q,u,c) if c else await q.answer('No active collections in this category.',show_alert=True)
  elif action=='task': await self.task(q,u,p[1])
  elif action=='vault': await self.vault(q,u,p[1],int(p[2]))
  elif action=='admin': await self.admin_callback(q,p[1:])
  elif action=='pay': await self.payment_callback(q,u,p[1:])
 async def menu(self,q,which,u):
  if which=='home':return await self.edit(q,await self.welcome(u),kb.menu())
  if which=='profile':
   a=await self.db.unlocked_collections.count_documents({'user_id':u['telegram_id']});b=await self.db.saved_collections.count_documents({'user_id':u['telegram_id']})
   t=f'👤 <b>USER PROFILE</b>\n\nAccount ID: <code>{u["telegram_id"]}</code>\nBalance: {u["balance"]} Tokens\n\nCollections:\n📦 Unlocked: {a}\n🔖 Saved: {b}\n\nEconomy Telemetry:\n💰 Total Earned Tokens: {u["total_earned"]}\n💸 Total Spent Tokens: {u["total_spent"]}\n🧩 Tasks Solved: {u["tasks_completed"]}\n👥 Friends Referred: {u["friends_referred"]}\n🎬 Daily Free Usage: {u["daily_watch_count"]} / {(await self.settings.get())["daily_free_limit"]}'
   return await self.edit(q,t,kb.profile())
  if which=='help':return await self.edit(q,"🎀 <b>CUTE ASSISTANT'S GUIDE & MANUAL</b> (⁄ ⁄•⁄ω⁄•⁄ ⁄)✨\n━━━━━━━━━━━━━━━━━━━━\n<i>U-Uwahh, don't worry if you get lost, Senpai! I'm here to explain everything! 🌸</i>\n\n<b>1. Instant Media Stream 🎬:</b>\n• Tap <b>Start Watching</b> to browse.\n• Use Next or Previous and Categories.\n\n<b>2. One-Tap Unlocking & Media Albums 📦:</b>\n• Unlock delivers the full collection.\n• Your Profile Vault keeps it available.\n• Delivered media may clean up automatically.\n\n<b>3. Free Token Rewards 👛:</b>\n• Complete sponsor tasks, use /checkin, and refer friends (+5 by default).\n━━━━━━━━━━━━━━━━━━━━\n🌸 <i>Tap Main Menu whenever you need me!</i>",K([[B('▶️ Start Watching','menu:start')],[B('👤 Profile','menu:profile'),B('🏠 Main Menu','menu:home')]]))
  if which=='categories':
   cats=await self.db.categories.find({'active':True}).sort('name',1).to_list(None); lines=['🎀 <b>EXPLORE CATEGORIES, SENPAI~!</b> ✨','━━━━━━━━━━━━━━━━━━━━','<i>Filter feeds by curated categories:</i>','']
   rows=[]
   for x in cats:
    count=await self.db.collections.count_documents({'category_id':str(x['_id']),'active':True});lines.append(f'• <b>{x["name"]}</b> — {count} collections'+(f'\n  {x["description"]}' if x.get('description') else ''));
    if not rows or len(rows[-1])==2:rows.append([])
    rows[-1].append(B(x['name'][:40],f'cat:{x["_id"]}'))
   return await self.edit(q,'\n'.join(lines),kb.categories(rows))
  if which=='earn':
   ss=await self.db.shorteners.find({'enabled':True}).to_list(None); rows=[]
   for s in ss:
    if not rows or len(rows[-1])==2:rows.append([])
    rows[-1].append(B(f'👀 {s["name"]}'[:55],f'task:{s["_id"]}'))
   rows.append([B('🏠 Main Menu','menu:home')]);return await self.edit(q,f'🎀 <b>EARN FREE TOKENS, SENPAI~!</b> ✨\n━━━━━━━━━━━━━━━━━━━━\n\n👛 <b>Your Balance:</b> {u["balance"]} Tokens\n\n1. Tap a task.\n2. Complete sponsor verification.\n3. Return to the bot.\n4. Tokens are added instantly after valid verification.\n\n🌸 Each task has its own cooldown.',K(rows))
  if which=='refer':return await self.edit(q,f'👥 <b>REFER FRIENDS</b>\n\nShare your personal invite link:\nhttps://t.me/{self.config.bot_username}?start={u["telegram_id"]}\n\nEarn {(await self.settings.get())["referral_reward"]} Tokens for each new friend!',kb.back())
  if which=='buy':
   s=await self.settings.get();return await self.edit(q,'Choose a token package:\nToken rate: '+str(s.get('tokens_per_rupee',2))+' per ₹1',self.payment_plans(int(s.get('tokens_per_rupee',2))))
  if which=='start':
   s=await self.settings.get()
   if not await self.users.daily_view(u['telegram_id'],s['daily_free_limit']):return await self.edit(q,'🎬 <b>Daily free limit reached</b>\n<blockquote><i>Earn tokens or unlock a collection to keep watching.</i></blockquote>',K([[B('💰 Earn Tokens','menu:earn')],[B('📦 Browse Collections','menu:start'),B('🏠 Main Menu','menu:home')]]))
   c=await self.collections.latest();return await self.show_collection(q,u,c) if c else await self.edit(q,'📭 No active collections are available yet.',kb.back())
 async def collection_card_parts(self,c):
  """Return formatted collection caption and deep-link URL for a collection card."""
  cat=await self.db.categories.find_one({'_id':ObjectId(c['category_id'])}) if c.get('category_id') else None
  token=await self.collections.share_token(c)
  username=getattr(self.config,'bot_username','')
  share_url=f'https://t.me/{username}?start={token}' if username else None
  return collection_text(c,(cat or {}).get('name','Uncategorized')), share_url
 async def collection_card(self,c,saved=False,user_id=None):
  """Build collection card caption and Start Watching inline keyboard."""
  if user_id is not None:
   saved=bool(await self.db.saved_collections.find_one({'user_id':user_id,'collection_id':c['_id']}))
  text,share_url=await self.collection_card_parts(c)
  return text, kb.card(str(c['_id']),saved,share_url)
 async def show_collection(self,q,u,c):
  s=await self.settings.get();await self.collections.viewed(u['telegram_id'],c,s['view_window_seconds'])
  text,markup=await self.collection_card(c,user_id=u['telegram_id'])
  try:
   from pyrogram.types import InputMediaPhoto
   if q.message.photo: return await q.message.edit_media(InputMediaPhoto(c['cover_file_id'],caption=text),reply_markup=markup)
   await q.message.reply_photo(c['cover_file_id'],caption=text,reply_markup=markup); return await self.edit(q,'📦 <b>Collection card opened below.</b>',kb.back())
  except Exception: return await self.edit(q,text,markup)
 async def show_collection_message(self,m,u,c):
  s=await self.settings.get();await self.collections.viewed(u['telegram_id'],c,s['view_window_seconds'])
  text,markup=await self.collection_card(c,user_id=u['telegram_id'])
  try:return await m.reply_photo(c['cover_file_id'],caption=text,reply_markup=markup)
  except Exception:return await m.reply_text(text,reply_markup=markup)
 async def collection_action(self,q,u,p):
  c=await self.collections.get(p[2]);
  if not c:return await q.answer('This collection no longer exists.',show_alert=True)
  if p[1]=='save':await q.answer('Saved!' if await self.collections.toggle_save(u['telegram_id'],c['_id']) else 'Removed from saved collections.');return await self.show_collection(q,u,c)
  state=await self.collections.unlock(u['telegram_id'],c)
  if state=='insufficient':return await self.edit(q,f'❌ <b>Insufficient Balance</b>\n\nRequired: {c["price"]} Tokens\nYour balance: {u["balance"]} Tokens',K([[B('💰 Earn Tokens','menu:earn')],[B('🏠 Main Menu','menu:home')]]))
  if state in ('unlocked','already'):
   await q.answer('Already unlocked — sending again.' if state=='already' else 'Unlocked! Sending media.')
   s=await self.settings.get(); count=await self.media.deliver(self.app,u['telegram_id'],c,s['cleanup_after_minutes'],s['cleanup_enabled'],s.get('protected_content',False))
   if not count:await q.message.reply_text('⚠️ This collection has no deliverable media. Please contact an admin.')
 def payment_plans(self,rate=2):
  return K([[B(f'₹{rupees} · {rupees*rate} tokens',f'pay:plan:{rupees}') for rupees in (20,50)], [B(f'₹{rupees} · {rupees*rate} tokens',f'pay:plan:{rupees}') for rupees in (100,200)], [B('👤 Profile','menu:profile')]])
 async def payment_callback(self,q,u,p):
  if not p:return
  if p[0]=='plans':
   settings=await self.settings.get()
   return await self.edit(q,'Choose a token package:\nToken rate: '+str(settings.get('tokens_per_rupee',2))+' per ₹1',K([[B(f'₹{rupees} · {rupees*settings.get("tokens_per_rupee",2)} tokens',f'pay:plan:{rupees}') for rupees in (20,50)],[B(f'₹{rupees} · {rupees*settings.get("tokens_per_rupee",2)} tokens',f'pay:plan:{rupees}') for rupees in (100,200)],[B('👤 Profile','menu:profile')]]))
  if p[0]=='plan' and len(p)>1:
   try: rupees=int(p[1])
   except ValueError:return await q.answer('Invalid package.',show_alert=True)
   if rupees not in (20,50,100,200):return await q.answer('Invalid package.',show_alert=True)
   s=await self.settings.get(); upi=s.get('upi_id','').strip()
   if not upi:return await q.answer('Payments are not configured yet. Contact an admin.',show_alert=True)
   tokens=rupees*int(s.get('tokens_per_rupee',2)); intent={'user_id':u['telegram_id'],'active_user_id':u['telegram_id'],'rupees':rupees,'tokens':tokens,'status':'awaiting_payment','created_at':now(),'username':u.get('username'),'first_name':u.get('first_name')}
   active=await self.db.payment_requests.find_one({'user_id':u['telegram_id'],'status':{'$in':['awaiting_payment','awaiting_screenshot','pending','reviewing_approve','reviewing_reject']}})
   if active and active['status'] in ('pending','reviewing_approve','reviewing_reject'):
    return await q.answer('Your screenshot is already under review.',show_alert=True)
   try:
    if active:
     await self.db.payment_requests.update_one({'_id':active['_id']},{'$set':intent})
     request=await self.db.payment_requests.find_one({'_id':active['_id']})
    else:
     created=await self.db.payment_requests.insert_one(intent)
     request=await self.db.payment_requests.find_one({'_id':created.inserted_id})
   except DuplicateKeyError:
    return await q.answer('You already have an active payment request.',show_alert=True)
   uri=f'upi://pay?pa={upi}&pn=Token%20Purchase&am={rupees:.2f}&cu=INR&tn=Tokens%20{tokens}'
   try:
    import qrcode
    image=qrcode.make(uri); buffer=io.BytesIO(); image.save(buffer,format='PNG'); buffer.seek(0)
   except Exception as exc:
    log.exception('could not generate UPI QR')
    return await q.answer('QR generation is unavailable. Please contact an admin.',show_alert=True)
   caption=f'💳 <b>Token purchase</b>\n\nAmount: <b>₹{rupees}</b>\nTokens: <b>{tokens}</b>\nUPI ID: <code>{escape(upi)}</code>\nAccount: {escape(u.get("first_name") or "User")} (<code>{u["telegram_id"]}</code>)\nPayment reference: <code>{request["_id"]}</code>\n\nPay using this QR, then tap “Send payment screenshot”.'
   return await q.message.reply_photo(buffer,caption=caption,reply_markup=K([[B('📷 Send payment screenshot',f'pay:screenshot:{request["_id"]}')],[B('❌ Cancel','pay:cancel')]]))
  if p[0]=='screenshot' and len(p)>1:
   request=await self.db.payment_requests.find_one({'_id':ObjectId(p[1]),'user_id':u['telegram_id'],'status':'awaiting_payment'})
   if not request:return await q.answer('This payment request is no longer active.',show_alert=True)
   await self.db.payment_requests.update_one({'_id':request['_id'],'status':'awaiting_payment'},{'$set':{'status':'awaiting_screenshot'}})
   return await q.message.reply_text('Please send your payment screenshot as a photo or image document. Use /cancel to cancel.')
  if p[0]=='cancel':
   await self.db.payment_requests.update_one({'user_id':u['telegram_id'],'status':{'$in':['awaiting_payment','awaiting_screenshot']}},{'$set':{'status':'cancelled','updated_at':now()},'$unset':{'active_user_id':''}})
   return await self.edit(q,'Payment request cancelled.',kb.profile())
 async def submit_payment_screenshot(self,m,request):
  changed=await self.db.payment_requests.update_one({'_id':request['_id'],'status':'awaiting_screenshot'},{'$set':{'status':'pending','screenshot_message_id':m.id,'submitted_at':now()}})
  if not changed.modified_count:return await m.reply_text('This screenshot was already submitted. Your payment is being processed.')
  name=escape(request.get('first_name') or 'User'); username='@'+escape(request['username']) if request.get('username') else '(no username)'
  caption=f'💳 <b>Token payment review</b>\n\nUser: {name} {username}\nUser ID: <code>{request["user_id"]}</code>\nPayment ID: <code>{request["_id"]}</code>\nPaid: ₹{request["rupees"]}\nTokens requested: {request["tokens"]}\nSubmitted: {now().strftime("%Y-%m-%d %H:%M UTC")}\n\nReview this screenshot and payment.'
  markup=K([[B('✅ Approve',f'admin:payment:{request["_id"]}:approve'),B('❌ Reject',f'admin:payment:{request["_id"]}:reject')]])
  admins=await self.db.bot_admins.find({}).to_list(None); ids={*self.config.admin_ids,*(x['telegram_id'] for x in admins)}
  sent=0
  for aid in ids:
   try:
    await self.app.copy_message(aid,m.chat.id,m.id)
    await self.app.send_message(aid,caption,reply_markup=markup); sent+=1
   except Exception:log.exception('could not send payment review to admin_id=%s',aid)
  await m.reply_text('✅ Screenshot received. Your payment is being processed; please allow 10–15 minutes for review.')
  if not sent:await self.notify_admins('payment review delivery',RuntimeError('No admin received the payment review'),payment_id=request['_id'],user_id=request['user_id'])
 async def review_payment(self,q,payment_id,decision):
  if decision not in ('approve','reject'):return await q.answer('Invalid action.',show_alert=True)
  try: oid=ObjectId(payment_id)
  except Exception:return await q.answer('Invalid payment request.',show_alert=True)
  status='approved' if decision=='approve' else 'rejected'; processing='reviewing_'+decision
  request=await self.db.payment_requests.find_one_and_update({'_id':oid,'status':'pending'},{'$set':{'status':processing,'reviewed_by':q.from_user.id,'reviewed_at':now()}},return_document=True)
  if not request:
   request=await self.db.payment_requests.find_one({'_id':oid,'status':processing})
   if not request:return await q.answer('Already reviewed, or another decision is being processed.',show_alert=True)
  if decision=='approve':
   credited=await self.tokens.credit_payment(request['user_id'],str(oid),request['tokens'],f'Approved UPI payment ₹{request["rupees"]}')
   if not credited:return await q.answer('User account is unavailable; this review can be retried.',show_alert=True)
   message=f'✅ Your payment of ₹{request["rupees"]} was approved. {request["tokens"]} tokens have been added to your profile.'
  else:message='❌ Your payment screenshot was rejected. Please retry with a clear screenshot and correct payment details.'
  finalized=await self.db.payment_requests.find_one_and_update({'_id':oid,'status':processing},{'$set':{'status':status,'completed_at':now()},'$unset':{'active_user_id':''}},return_document=True)
  if not finalized:return await q.answer('Payment decision was already completed.',show_alert=True)
  try:await self.app.send_message(request['user_id'],message)
  except Exception:log.exception('could not notify user about payment_id=%s',oid)
  try:await q.message.edit_reply_markup(reply_markup=None)
  except Exception:pass
  return await q.answer('Payment '+status+'.')
 async def _deliver_broadcast(self,send_fn):
  users=self.db.users.find({}, {'telegram_id':1}).sort('telegram_id',1).batch_size(100); sent=failed=0
  async for user in users:
   retries=0
   while True:
    try:
     await send_fn(user['telegram_id'])
     sent+=1;break
    except Exception as exc:
     if type(exc).__name__=='FloodWait' and retries<3:
      await asyncio.sleep(max(1,getattr(exc,'value',1)));retries+=1;continue
     failed+=1;break
  return sent, failed
 async def broadcast_collection_picker(self,q,page=0):
  """Show paginated active collections so an admin can pick one to broadcast."""
  total=await self.db.collections.count_documents({'active':True})
  page,pages,size=page_data(total,page)
  items=await self.db.collections.find({'active':True}).sort('created_at',-1).skip(page*size).limit(size).to_list(size)
  lines=['📦 <b>BROADCAST COLLECTION</b>','',f'Select a collection to broadcast ({total} active):' if total else 'No active collections available to broadcast.']
  rows=[]
  for index,item in enumerate(items,page*size+1):
   lines.append(f'{index}. <b>{escape(item["title"])}</b> — {item.get("media_count",0)} files · {item.get("price",0)} tokens')
   rows.append([B(f'📦 {item["title"][:45]}',f'admin:broadcast:select:{item["_id"]}')])
  if pages>1:
   rows.append(kb.pager('admin:broadcast:collection',page,pages))
  rows.append([B('◀️ Back','admin:broadcast'),B('🏠 Admin Menu','admin:home')])
  return await self.edit(q,'\n'.join(lines),K(rows))
 async def broadcast_collection_preview(self,q,collection_id):
  """Preview the exact Start Watching card for a collection and ask for confirmation."""
  c=await self.collections.get(collection_id)
  if not c:return await q.answer('Collection not found or inactive.',show_alert=True)
  await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'broadcast'})
  await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'broadcast','step':'confirm','collection_id':str(c['_id']),'created_at':now()})
  text,markup=await self.collection_card(c,saved=False)
  if c.get('cover_file_id'):
   try:await q.message.reply_photo(c['cover_file_id'],caption=text,reply_markup=markup)
   except Exception:await q.message.reply_text(text,reply_markup=markup)
  else:
   await q.message.reply_text(text,reply_markup=markup)
  return await q.message.reply_text(f'📢 <b>Broadcast preview above</b>\n\nCollection: <b>{escape(c["title"])}</b>\nConfirm to send this collection card with Start Watching buttons to all registered users.',reply_markup=K([[B('✅ Confirm broadcast','admin:broadcast_confirm:send'),B('❌ Cancel','admin:broadcast_confirm:cancel')]]))
 async def broadcast_confirm(self,q,choice):
  session=await self.db.admin_sessions.find_one({'admin_id':q.from_user.id,'kind':'broadcast','step':'confirm'})
  if not session:return await q.answer('This broadcast has expired.',show_alert=True)
  await self.db.admin_sessions.delete_one({'_id':session['_id']})
  if choice=='cancel':return await self.edit(q,'Broadcast cancelled.',admin_kb())
  if session.get('collection_id'):
   c=await self.collections.get(session['collection_id'])
   if not c:return await self.edit(q,'❌ This collection is no longer active or available.',admin_kb())
   text,share_url=await self.collection_card_parts(c)
   saved_docs=await self.db.saved_collections.find({'collection_id':c['_id']},{'user_id':1}).to_list(None)
   saved_users={doc['user_id'] for doc in saved_docs}
   markup_unsaved=kb.card(str(c['_id']),False,share_url)
   markup_saved=kb.card(str(c['_id']),True,share_url) if saved_users else markup_unsaved
   async def send_card(uid):
    markup=markup_saved if uid in saved_users else markup_unsaved
    if c.get('cover_file_id'):await self.app.send_photo(uid,c['cover_file_id'],caption=text,reply_markup=markup)
    else:await self.app.send_message(uid,text,reply_markup=markup)
   sent,failed=await self._deliver_broadcast(send_card)
  else:
   async def send_custom(uid):
    if session.get('source_message_id'):await self.app.copy_message(uid,session['source_chat_id'],session['source_message_id'])
    else:await self.app.send_message(uid,session['text'],parse_mode=None)
   sent,failed=await self._deliver_broadcast(send_custom)
  return await self.edit(q,f'📢 Broadcast finished.\nDelivered: {sent}\nFailed: {failed}',admin_kb())
 async def broadcast_command(self,m):
  if not await self.admin_ok(m.from_user.id):return await m.reply_text('❌ Access denied.')
  text=' '.join(m.command[1:]).strip() if len(m.command)>1 else ''
  if not text:
   await self.db.admin_sessions.delete_many({'admin_id':m.from_user.id,'kind':'broadcast'})
   return await m.reply_text('📢 <b>BROADCAST</b>\n\nChoose what you want to broadcast to all users:',reply_markup=broadcast_kb())
  await self.db.admin_sessions.delete_many({'admin_id':m.from_user.id,'kind':'broadcast'})
  await self.db.admin_sessions.insert_one({'admin_id':m.from_user.id,'kind':'broadcast','step':'confirm','text':text,'created_at':now()})
  return await m.reply_text(f'<b>Broadcast preview</b>\n\n{escape(text)}',reply_markup=K([[B('✅ Confirm broadcast','admin:broadcast_confirm:send'),B('❌ Cancel','admin:broadcast_confirm:cancel')]]))
 async def task(self,q,u,sid):
  try:s=await self.db.shorteners.find_one({'_id':ObjectId(sid),'enabled':True})
  except Exception:s=None
  if not s:return await q.answer('Task unavailable.',show_alert=True)
  try:task,error,error_detail=await self.shorteners.create(u['telegram_id'],s,await self.settings.get())
  except Exception as exc:
   log.exception('task creation failed user_id=%s shortener_id=%s',u['telegram_id'],sid)
   await self.notify_admins('shortener task creation',exc,user_id=u['telegram_id'],provider=s.get('name'),shortener_id=sid)
   return await q.answer('❌ The sponsor task could not be created. The admin has been notified.',show_alert=True)
  if error:
   if error.startswith('⏳'):
    return await q.message.reply_text(f'⏳ <b>Task already completed</b>\n<blockquote>{error[2:]}</blockquote>\n<i>Please wait for the cooldown before trying this sponsor again.</i>')
   if error.startswith('❌'):
    await self.notify_admins('shortener API request',RuntimeError(error_detail or error),user_id=u['telegram_id'],provider=s.get('name'),shortener_id=sid)
   return await q.answer(error,show_alert=True)
  await q.message.reply_text(f'📋 <b>Task: {s["name"]}</b>\n\n🎁 <b>Reward:</b> <u>+{s["reward_tokens"]} Tokens</u>\n\n<b>3 Quick Steps:</b>\n1. Tap <b>Open Verification Link</b> below\n2. Complete the quick <i>30-sec sponsor verification</i>\n3. Tap <b>Start</b> when returned to Telegram to claim your tokens!\n\n<blockquote><i>Link is valid for 30 minutes. Available once every {s["cooldown_hours"]} hours.</i></blockquote>',reply_markup=K([[B('🔗 Open Verification Link',url=task['url'])]]))
 async def vault(self,q,u,kind,page):
  source='unlocked_collections' if kind=='unlocked' else 'saved_collections'; total=await self.db[source].count_documents({'user_id':u['telegram_id']});page,pages,size=page_data(total,page);items=await self.db[source].find({'user_id':u['telegram_id']}).sort('unlocked_at' if kind=='unlocked' else 'saved_at',-1).skip(page*size).limit(size).to_list(size);rows=[];text=f'📦 <b>YOUR {kind.upper()} COLLECTIONS</b>\n\n'
  for i,x in enumerate(items,page*size+1):
   c=await self.db.collections.find_one({'_id':x['collection_id']});
   if c: text+=f'{i}. {c["title"]}\n';rows.append([B(c['title'][:50],f'vaultopen:{kind}:{c["_id"]}')])
  if not items:text+='No collections yet.'
  rows += [[*kb.pager(f'vault:{kind}',page,pages)],[B('👤 Profile','menu:profile')]];await self.edit(q,text,K(rows))
 async def update_bot_commands(self,q):
  """Register all bot commands and descriptions in Telegram's global menu."""
  from pyrogram.types import BotCommand, BotCommandScopeDefault
  commands=[BotCommand(cmd,desc) for cmd,desc in BOT_COMMANDS]
  await self.app.set_bot_commands(commands,scope=BotCommandScopeDefault())
  lines='\n'.join(f'• <code>/{cmd}</code> — {escape(desc)}' for cmd,desc in BOT_COMMANDS)
  return await self.edit(q,f'✅ <b>Bot Commands Updated ({len(BOT_COMMANDS)})</b>\n\n{lines}\n\n<i>All commands are now visible in the Telegram menu.</i>',K([[B('🔄 Update Again','admin:commands')],[B('🏠 Admin Menu','admin:home')]]))
 async def admin(self,m):
  if not await self.admin_ok(m.from_user.id):return await m.reply_text('❌ <b>Access denied</b>\n<i>You are not authorized to open the admin panel.</i>')
  await m.reply_text('🛠 <b>ADMIN PANEL</b>',reply_markup=admin_kb())
 async def admin_callback(self,q,p):
  if not await self.admin_ok(q.from_user.id): return await q.answer('Unauthorized.',show_alert=True)
  section=p[0]; action=p[1] if len(p)>1 else None
  if section=='home': return await self.edit(q,'🛠 <b>ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ</b>',admin_kb())
  if section=='storage':
   _, report=await self.storage.status(self.app); return await self.edit(q,report,K([[B('🔄 Test Again','admin:storage')],[B('🏠 Admin Menu','admin:home')]]))
  if section=='commands':
   return await self.update_bot_commands(q)
  if section=='admins' and action=='add':
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'admin'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'admin','created_at':now()})
   return await q.message.reply_text('👮 <b>ADD ADMIN</b>\n<blockquote>Send the new administrator’s <u>numeric Telegram ID</u>.</blockquote>\n<i>Use /cancel to stop this action.</i>')
  if section=='admins':
   dynamic=await self.db.bot_admins.find({}).sort('created_at',1).to_list(None)
   static=', '.join(str(item) for item in sorted(self.config.admin_ids)) or 'None'
   added=', '.join(str(item['telegram_id']) for item in dynamic) or 'None'
   text=f'👮 <b>ADMINISTRATORS</b>\n\n<b>Owner admins:</b> <code>{static}</code>\n<b>Added admins:</b> <code>{added}</code>\n\n<i>Added admins keep access after a bot restart.</i>'
   return await self.edit(q,text,K([[B('➕ Add Admin','admin:admins:add')],[B('🏠 Admin Menu','admin:home')]]))
  if section=='shorteners' and action=='add':
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'shortener'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'shortener','step':'name','data':{},'created_at':now()})
   return await q.message.reply_text('🔗 <b>ᴀᴅᴅ sʜᴏʀᴛᴇɴᴇʀ</b>\n\nSend the <b>shortener name</b>.')
  if section=='shorteners' and action=='delete' and len(p)>2:
   try: await self.db.shorteners.delete_one({'_id':ObjectId(p[2])})
   except Exception: pass
   return await q.answer('Shortener removed.')
  if section=='shorteners':
   items=await self.db.shorteners.find({}).sort('created_at',-1).to_list(None); rows=[]; text='🔗 <b>sʜᴏʀᴛᴇɴᴇʀs</b>\n\n'
   for item in items:
    text+=f'• <b>{item["name"]}</b> — {item.get("reward_tokens",0)} tokens / {item.get("cooldown_hours",0)}h ({"enabled" if item.get("enabled") else "disabled"})\n'; rows.append([B('🗑 Remove '+item['name'][:24],f'admin:shorteners:delete:{item["_id"]}')])
   if not items:text+='No shorteners configured yet.\n'
   rows += [[B('➕ Add New','admin:shorteners:add')],[B('🏠 Admin Menu','admin:home')]]; return await self.edit(q,text,K(rows))
  if section=='categories' and action=='add':
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'category'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'category','step':'name','data':{}})
   return await q.message.reply_text('📂 <b>ᴀᴅᴅ ᴄᴀᴛᴇɢᴏʀʏ</b>\n\nSend the category name.')
  if section=='categories' and action=='delete' and len(p)>2:
   try:
    oid=ObjectId(p[2])
    # Detach collections so demo categories can be removed without orphaned UI state.
    await self.db.collections.update_many({'category_id':str(oid)},{'$set':{'category_id':None,'updated_at':now()}})
    await self.db.categories.delete_one({'_id':oid})
   except Exception:return await q.answer('Invalid category.',show_alert=True)
   return await q.answer('Category removed; dependent collections are now Uncategorized.')
  if section=='categories':
   items=await self.db.categories.find({}).sort('name',1).to_list(None); rows=[]; text='📂 <b>ᴄᴀᴛᴇɢᴏʀɪᴇs</b>\n\n'
   for item in items:
    count=await self.db.collections.count_documents({'category_id':str(item['_id'])}); text+=f'• <b>{item["name"]}</b> — {count} collections\n'; rows.append([B('🗑 Remove '+item['name'][:24],f'admin:categories:delete:{item["_id"]}')])
   if not items:text+='No categories yet.\n'
   rows += [[B('➕ Add Category','admin:categories:add')],[B('🏠 Admin Menu','admin:home')]]; return await self.edit(q,text,K(rows))
  if section=='set' and action:
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'setting'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'setting','key':action})
   return await q.message.reply_text(f'⚙️ Send a new value for <b>{action}</b>.')
  if section in ('economy','rewards','settings','system'):
   values=await self.settings.get(); keys={'economy':['daily_free_limit','default_collection_price','tokens_per_rupee','upi_id'],'rewards':['checkin_base_reward','checkin_streak_bonus','referral_reward'],'settings':['cleanup_enabled','cleanup_after_minutes','protected_content'],'system':['maintenance_mode']}[section]
   rows=[[B(f'{key}: {values.get(key)}',f'admin:set:{key}')] for key in keys]; rows.append([B('🏠 Admin Menu','admin:home')])
   return await self.edit(q,f'⚙️ <b>{section.upper()}</b>\n\nTap a value to update it.',K(rows))
  if section=='collections' and action=='delete' and len(p)>2:
   try:
    oid=ObjectId(p[2]); await self.db.collection_media.delete_many({'collection_id':oid}); await self.db.collections.delete_one({'_id':oid})
   except Exception:return await q.answer('Invalid collection.',show_alert=True)
   return await q.answer('Collection deleted.')
  if section=='collections':
   items=await self.db.collections.find({}).sort('created_at',-1).to_list(None); rows=[]; text='🗂 <b>ᴄᴏʟʟᴇᴄᴛɪᴏɴs</b>\n\n'
   for item in items:
    text+=f'• <b>{item["title"]}</b> — {item.get("media_count",0)} files\n'; rows.append([B('🗑 Delete '+item['title'][:24],f'admin:collections:delete:{item["_id"]}')])
   if not items:text+='No collections yet.\n'
   rows += [[B('➕ Add Collection','admin:flow:newcollection')],[B('🏠 Admin Menu','admin:home')]]
   return await self.edit(q,text,K(rows))
  if section=='stats':
   users=await self.db.users.count_documents({}); cols=await self.db.collections.count_documents({}); return await self.edit(q,f'📊 <b>sᴛᴀᴛɪsᴛɪᴄs</b>\n\n👥 Users: {users}\n📦 Collections: {cols}\n🔓 Unlocks: {await self.db.unlocked_collections.count_documents({})}',K([[B('🏠 Admin Menu','admin:home')]]))
  if section=='users':
   page=int(p[2]) if action=='page' and len(p)>2 and p[2].isdigit() else 0
   size=20; total=await self.db.users.count_documents({}); pages=max(1,(total+size-1)//size)
   page=max(0,min(page,pages-1)); users=await self.db.users.find({}).sort('created_at',-1).skip(page*size).limit(size).to_list(size)
   lines=[f'👥 <b>USERS</b> — {total} total', '<i>All accounts are listed, including banned users.</i>', '']
   for item in users:
    name=escape(item.get('first_name') or 'Unknown'); username=f'@{escape(item["username"])}' if item.get('username') else 'no username'
    status='🚫 Banned' if item.get('is_banned') else '✅ Active'
    lines.append(f'• <b>{name}</b> ({username})\n  <code>{item["telegram_id"]}</code> · {item.get("balance",0)} tokens · {status}')
   if not users: lines.append('No users have started the bot yet.')
   rows=[]
   if pages>1:
    rows.append([B('◀️ Previous',f'admin:users:page:{page-1}') if page else B('·','noop'),B(f'{page+1}/{pages}','noop'),B('Next ▶️',f'admin:users:page:{page+1}') if page+1<pages else B('·','noop')])
   rows += [[B('🪙 Change User Tokens','admin:tokens:change')],[B('🏠 Admin Menu','admin:home')]]
   return await self.edit(q,'\n'.join(lines),K(rows))
  if section=='tokens' and action=='change':
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'token_change'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'token_change','step':'user_id','created_at':now()})
   return await q.message.reply_text('🪙 <b>CHANGE USER TOKENS</b>\n\nSend the user’s <b>numeric Telegram ID</b>.\n<i>Use /cancel to stop this action.</i>')
  if section=='broadcast':
   if action=='custom':
    await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'broadcast'})
    await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'broadcast','step':'content','created_at':now()})
    return await q.message.reply_text('📢 Send the text or media you want to broadcast. It will be shown for confirmation before sending. Use /cancel to stop.')
   if action=='collection':
    page=int(p[2]) if len(p)>2 and p[2].isdigit() else 0
    return await self.broadcast_collection_picker(q,page)
   if action=='select' and len(p)>2:
    return await self.broadcast_collection_preview(q,p[2])
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'broadcast'})
   return await self.edit(q,'📢 <b>BROADCAST</b>\n\nChoose what you want to broadcast to all users:',broadcast_kb())
  if section=='broadcast_confirm' and len(p)>1:
   return await self.broadcast_confirm(q,p[1])
  if section=='payment' and len(p)>2: return await self.review_payment(q,p[1],p[2])
  if section=='flow':
   await self.db.admin_sessions.delete_many({'admin_id':q.from_user.id,'kind':'collection'})
   await self.db.admin_sessions.insert_one({'admin_id':q.from_user.id,'kind':'collection','stage':'title','media':[],'created_at':now()})
   return await q.message.reply_text('🗂 <b>ᴀᴅᴅ ᴄᴏʟʟᴇᴄᴛɪᴏɴ</b>\n\nSend the collection <b>title</b>.')
 async def input(self,m):
  # Payment uploads come from regular users; process them before the admin-only workflows.
  if m.photo or (m.document and (m.document.mime_type or '').startswith('image/')):
   request=await self.db.payment_requests.find_one({'user_id':m.from_user.id,'status':'awaiting_screenshot'})
   if request:return await self.submit_payment_screenshot(m,request)
  # Guided collection uploads are persisted, so bot restarts do not lose admin state.
  if not await self.admin_ok(m.from_user.id):return
  broadcast=await self.db.admin_sessions.find_one({'admin_id':m.from_user.id,'kind':'broadcast','step':'content'})
  if broadcast and not (m.text or m.caption or m.photo or m.video or m.document):return await m.reply_text('Send a text message or supported media.')
  if broadcast:
   await self.db.admin_sessions.update_one({'_id':broadcast['_id']},{'$set':{'step':'confirm','source_chat_id':m.chat.id,'source_message_id':m.id}})
   return await m.reply_text('Preview source saved. Confirm to send it to all registered users.',reply_markup=K([[B('✅ Confirm broadcast','admin:broadcast_confirm:send'),B('❌ Cancel','admin:broadcast_confirm:cancel')]]))
  session=await self.db.admin_sessions.find_one({'admin_id':m.from_user.id,'kind':'collection'})
  if session and (m.photo or m.video) and session.get('stage') in ('cover','media'):
   if session.get('stage')=='cover':

    try: cover=await self.storage.archive(self.app,m)
    except Exception: return await m.reply_text('❌ Could not archive cover to the Storage Channel. Use Admin → Storage Status/Test, then retry.')
    await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'cover':cover,'stage':'batch_first'}});return await m.reply_text('✅ <b>Cover saved</b>\n<blockquote>Now send the <u>first message link</u> from the storage channel batch.</blockquote>\n<i>Example: https://t.me/c/3995725849/123</i>')

   try: media=await self.storage.archive(self.app,m)
   except Exception: return await m.reply_text('❌ Could not archive media to the Storage Channel. Use Admin → Storage Status/Test, then retry.')
   await self.db.admin_sessions.update_one({'_id':session['_id']},{'$push':{'media':media}});return await m.reply_text('Media stored permanently. Send more or /finishcollection.')
  text=m.text or ''; parts=text.split(maxsplit=2)
  if session and text and not text.startswith('/') and session.get('stage') in ('batch_first','batch_last'):
   match=re.fullmatch(r'https?://t\.me/(?:c/(\d+)|[A-Za-z0-9_]+)/([0-9]+)/?',text.strip())
   if not match:return await m.reply_text('❌ <b>Invalid message link</b>\n<i>Send the full storage-channel message link, for example https://t.me/c/3995725849/123.</i>')
   if match.group(1) and match.group(1) != str(self.config.storage_channel_id).removeprefix('-100'):return await m.reply_text('❌ <b>Wrong storage channel</b>\n<i>Send a link from this bot’s configured storage channel.</i>')
   message_id=int(match.group(2))
   if session['stage']=='batch_first':
    await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'batch_first_message_id':message_id,'stage':'batch_last'}})
    return await m.reply_text('📍 <b>First message saved</b>\n<blockquote>Now send the <u>last message link</u> from this storage batch.</blockquote>')
   try: media=await self.storage.batch(self.app,session['batch_first_message_id'],message_id)
   except Exception as exc:return await m.reply_text(f'❌ <b>Could not import batch</b>\n<i>{str(exc)}</i>')
   c={'title':session['title'],'description':session['description'],'category_id':session['category_id'],'cover_file_id':session['cover']['file_id'],'cover_storage_message_id':session['cover']['storage_message_id'],'price':session['price'],'views':0,'unlock_count':0,'media_count':len(media),'active':True,'created_at':now(),'updated_at':now()}
   result=await self.db.collections.insert_one(c)
   await self.db.collection_media.insert_many([{'collection_id':result.inserted_id,**item,'order':index} for index,item in enumerate(media)])
   await self.db.admin_sessions.delete_one({'_id':session['_id']})
   return await m.reply_text(f'✅ <b>Collection published!</b>\n<blockquote><b>{c["title"]}</b>\n📦 {len(media)} files imported from the storage channel.</blockquote>')
  if session and text and not text.startswith('/') and session.get('stage') in ('title','category','price','description'):
   stage=session['stage']
   if stage=='title':
    await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'title':text.strip(),'stage':'category'}}); return await m.reply_text('Send the <b>category name</b>.')
   if stage=='category':
    category=await self.db.categories.find_one({'name':text.strip(),'active':True})
    if not category:return await m.reply_text('❌ Category not found. Send its exact name or create it first in Admin → Categories.')
    await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'category_id':str(category['_id']),'stage':'price'}}); return await m.reply_text('Send the collection <b>token price</b>.')
   if stage=='price':
    try: price=int(text.strip())
    except ValueError:return await m.reply_text('❌ Send a whole-number token price.')
    if price<0:return await m.reply_text('❌ Price cannot be negative.')
    await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'price':price,'stage':'description'}}); return await m.reply_text('Send an optional <b>description</b>, or send <code>-</code> to skip.')
   description='' if text.strip()=='-' else text.strip()
   await self.db.admin_sessions.update_one({'_id':session['_id']},{'$set':{'description':description,'stage':'cover'}}); return await m.reply_text('Send the collection <b>cover image</b>.')
  token_flow=await self.db.admin_sessions.find_one({'admin_id':m.from_user.id,'kind':'token_change'})
  if token_flow and text and not text.startswith('/'):
   if token_flow['step']=='user_id':
    try: user_id=int(text.strip())
    except ValueError:return await m.reply_text('❌ Send only a numeric Telegram ID.')
    target=await self.db.users.find_one({'telegram_id':user_id})
    if not target:return await m.reply_text('❌ No user with that Telegram ID has started the bot.')
    await self.db.admin_sessions.update_one({'_id':token_flow['_id']},{'$set':{'step':'amount','user_id':user_id}})
    username=f'@{escape(target["username"])}' if target.get('username') else '(no username)'
    return await m.reply_text(f'👤 <b>User found</b>\nName: {escape(target.get("first_name") or "Unknown")}\nUsername: {username}\nID: <code>{user_id}</code>\nCurrent tokens: <b>{target.get("balance",0)}</b>\n\nSend the <b>new total token amount</b> for this user.')
   try: new_balance=int(text.strip())
   except ValueError:return await m.reply_text('❌ Send a whole-number token amount.')
   if new_balance<0:return await m.reply_text('❌ Token amount cannot be negative.')
   target=await self.db.users.find_one({'telegram_id':token_flow['user_id']})
   if not target:
    await self.db.admin_sessions.delete_one({'_id':token_flow['_id']})
    return await m.reply_text('❌ That user no longer exists. Start again from Change User Tokens.')
   previous=target.get('balance',0); difference=new_balance-previous
   await self.db.users.update_one({'telegram_id':target['telegram_id']},{'$set':{'balance':new_balance}})
   await self.db.token_transactions.insert_one({'user_id':target['telegram_id'],'amount':difference,'type':'ADMIN_SET','description':f'Admin set balance from {previous} to {new_balance}','created_at':now()})
   await self.db.admin_sessions.delete_one({'_id':token_flow['_id']})
   return await m.reply_text(f'✅ Tokens updated for <code>{target["telegram_id"]}</code>.\nPrevious: {previous}\nNew balance: <b>{new_balance}</b>')
  flow=await self.db.admin_sessions.find_one({'admin_id':m.from_user.id,'kind':{'$in':['shortener','category','setting','admin']}})
  if flow and text and not text.startswith('/'):
   if flow['kind']=='admin':
    try: new_admin_id=int(text.strip())
    except ValueError:return await m.reply_text('❌ <b>Invalid ID</b>\n<i>Send only a numeric Telegram ID.</i>')
    await self.db.bot_admins.update_one({'telegram_id':new_admin_id},{'$setOnInsert':{'telegram_id':new_admin_id,'added_by':m.from_user.id,'created_at':now()}},upsert=True)
    await self.db.admin_sessions.delete_one({'_id':flow['_id']})
    return await m.reply_text(f'✅ <b>Admin added</b>\n<blockquote><code>{new_admin_id}</code> can now use /admin.</blockquote>')
   if flow['kind']=='category':
    await self.db.categories.insert_one({'name':text.strip(),'description':'','active':True,'created_at':now()}); await self.db.admin_sessions.delete_one({'_id':flow['_id']}); return await m.reply_text(f'✅ Category <b>{text.strip()}</b> created.')
   if flow['kind']=='setting':
    value={'true':True,'false':False}.get(text.strip().lower(),text.strip())
    try:value=int(value)
    except (TypeError,ValueError):pass
    if flow['key']=='tokens_per_rupee' and (not isinstance(value,int) or value<1):return await m.reply_text('Send a whole number greater than zero.')
    if flow['key']=='daily_free_limit' and (not isinstance(value,int) or value<0):return await m.reply_text('Send a whole number greater than or equal to zero.')
    if flow['key']=='upi_id' and not re.fullmatch(r'[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}',str(value).strip()):return await m.reply_text('Send a valid UPI ID, for example <code>name@bank</code>.')
    await self.settings.set(flow['key'],value); await self.db.admin_sessions.delete_one({'_id':flow['_id']}); return await m.reply_text(f'✅ <b>{flow["key"]}</b> is now <b>{value}</b>.')
   data=flow.get('data',{}); step=flow['step']; order=['name','api_url','api_key','domain','alias_enabled','reward_tokens','cooldown_hours','alias_prefix']
   if step=='alias_enabled' and text.strip().lower() not in ('true','false'): return await m.reply_text('Please send exactly <b>true</b> or <b>false</b>.')
   if step in ('reward_tokens','cooldown_hours'):
    try:int(text.strip())
    except ValueError:return await m.reply_text('Please send a whole number.')
   data[step]=text.strip(); index=order.index(step)
   if step=='alias_enabled' and text.strip().lower()=='false': index=order.index('alias_prefix')
   if index==len(order)-1:
    doc={'name':data['name'],'api_url':data['api_url'],'api_key':data['api_key'],'domain':data['domain'],'enabled':True,'reward_tokens':int(data['reward_tokens']),'cooldown_hours':int(data['cooldown_hours']),'alias_enabled':data['alias_enabled'].lower()=='true','alias_prefix':data.get('alias_prefix',''),'created_at':now()}
    await self.db.shorteners.insert_one(doc); await self.db.admin_sessions.delete_one({'_id':flow['_id']}); return await m.reply_text(f'✅ <b>Shortener ready</b>\n\nName: {doc["name"]}\nDomain: {doc["domain"]}\nReward: {doc["reward_tokens"]} Tokens\nCooldown: {doc["cooldown_hours"]} hours\nAlias: {doc["alias_enabled"]}\n\n<i>Demo destination:</i> https://t.me/{self.config.bot_username}?start=shortener_demo')
   next_step=order[index+1]
   prompts={'api_url':'Now send the <b>API URL</b>.','api_key':'Now send the <b>API key</b>.','domain':'Now send the <b>domain</b>.','alias_enabled':'Enable aliases? Send <b>true</b> or <b>false</b>.','reward_tokens':'Send the <b>reward tokens</b>.','cooldown_hours':'Send the <b>cooldown hours</b>.','alias_prefix':'Send the <b>alias prefix</b>.'}
   await self.db.admin_sessions.update_one({'_id':flow['_id']},{'$set':{'step':next_step,'data':data}}); return await m.reply_text(prompts[next_step])
  if text == '/buttonstyles':
   from bot.utils.button_styles import test_keyboard
   keyboard, error = test_keyboard()
   if error:
    return await m.reply_text('⚠️ ButtonStyle is not supported by the installed Pyrofork runtime: ' + error)
   return await m.reply_text('Temporary ButtonStyle compatibility test. Telegram should render PRIMARY blue, SUCCESS green, and DANGER red.', reply_markup=keyboard)
  if text.startswith('/newcollection '):
   values=[x.strip() for x in text[len('/newcollection '):].split('|')]
   if len(values)<3:return await m.reply_text('Usage: /newcollection Title | category_id | price | optional description')
   try: price=int(values[2])
   except ValueError:return await m.reply_text('Price must be a non-negative integer.')
   cat=await self.db.categories.find_one({'name':values[1],'active':True})
   if not cat:return await m.reply_text('❌ Category not found. Open Admin → Categories and use the exact category name.')
   values[1]=str(cat['_id'])
   await self.db.admin_sessions.delete_many({'admin_id':m.from_user.id,'kind':'collection'})
   await self.db.admin_sessions.insert_one({'admin_id':m.from_user.id,'kind':'collection','stage':'cover','title':values[0],'category_id':values[1],'price':price,'description':values[3] if len(values)>3 else '','media':[],'created_at':now()});return await m.reply_text('Send collection cover image.')
  if text.startswith('/newbatchcollection '):
   values=[x.strip() for x in text[len('/newbatchcollection '):].split('|')]
   if len(values)<5:return await m.reply_text('❌ <b>Usage</b>\n<blockquote>/newbatchcollection Title | Category name | Price | First storage message ID | Last storage message ID | Optional description</blockquote>')
   try: price,first_id,last_id=int(values[2]),int(values[3]),int(values[4])
   except ValueError:return await m.reply_text('❌ <b>Invalid input</b>\n<i>Price and both message IDs must be whole numbers.</i>')
   category=await self.db.categories.find_one({'name':values[1],'active':True})
   if not category:return await m.reply_text('❌ <b>Category not found</b>\n<i>Use the exact active category name.</i>')
   try: media=await self.storage.batch(self.app,first_id,last_id)
   except Exception as exc:return await m.reply_text(f'❌ <b>Storage batch failed</b>\n<i>{str(exc)}</i>')
   cover=next((item for item in media if item.get('file_id')),None)
   c={'title':values[0],'description':values[5] if len(values)>5 else '','category_id':str(category['_id']),'cover_file_id':cover.get('file_id') if cover else None,'cover_storage_message_id':cover.get('storage_message_id') if cover else None,'price':price,'views':0,'unlock_count':0,'media_count':len(media),'active':True,'created_at':now(),'updated_at':now()}
   result=await self.db.collections.insert_one(c)
   await self.db.collection_media.insert_many([{'collection_id':result.inserted_id,**item,'order':index} for index,item in enumerate(media)])
   return await m.reply_text(f'✅ <b>Batch collection published</b>\n<blockquote>{c["title"]}: {len(media)} storage files imported.</blockquote>')
  if text=='/finishcollection' and session:
   if session.get('stage')!='media' or not session.get('media'):return await m.reply_text('Send a cover and at least one photo/video first.')
   c={'title':session['title'],'description':session['description'],'category_id':session['category_id'],'cover_file_id':session['cover']['file_id'],'cover_storage_message_id':session['cover']['storage_message_id'],'price':session['price'],'views':0,'unlock_count':0,'media_count':len(session['media']),'active':True,'created_at':now(),'updated_at':now()}; result=await self.db.collections.insert_one(c)
   await self.db.collection_media.insert_many([{'collection_id':result.inserted_id,**item,'order':i} for i,item in enumerate(session['media'])]);await self.db.admin_sessions.delete_one({'_id':session['_id']});return await m.reply_text(f'✅ Published collection {c["title"]} with {c["media_count"]} items.')
  if text.startswith('/newshortener '):
   fields=[x.strip() for x in text[len('/newshortener '):].split('|')]
   if len(fields)<6:return await m.reply_text('Usage: /newshortener Name | API URL | API key | Domain | Reward | Cooldown hours | alias prefix(optional)')
   try: reward,cooldown=int(fields[4]),int(fields[5])
   except ValueError:return await m.reply_text('Reward and cooldown must be integers.')
   await self.db.shorteners.insert_one({'name':fields[0],'api_url':fields[1],'api_key':fields[2],'domain':fields[3],'enabled':True,'reward_tokens':reward,'cooldown_hours':cooldown,'alias_enabled':len(fields)>6 and bool(fields[6]),'alias_prefix':fields[6] if len(fields)>6 else '','created_at':now()});return await m.reply_text('✅ Shortener added. Its API key is stored privately.')
  if text=='/listcategories':
   cats=await self.db.categories.find({}).to_list(None);return await m.reply_text('\n'.join(f'{x["_id"]} — {x["name"]} ({"active" if x["active"] else "disabled"})' for x in cats) or 'No categories.')
  if text=='/listcollections':
   items=await self.db.collections.find({}).sort('created_at',-1).limit(30).to_list(30);return await m.reply_text('\n'.join(f'{x["_id"]} — {x["title"]} ({"active" if x["active"] else "inactive"})' for x in items) or 'No collections.')
  if text.startswith('/newcategory '):
   data=text[len('/newcategory '):].split('|',1);await self.db.categories.insert_one({'name':data[0].strip(),'description':data[1].strip() if len(data)>1 else '','active':True,'created_at':now()});return await m.reply_text('✅ Category created.')
  if text.startswith('/set ') and len(parts)==3:
   key,value=parts[1],parts[2]; value={'true':True,'false':False}.get(value.lower(),value)
   try:value=int(value)
   except ValueError:pass
   await self.settings.set(key,value);return await m.reply_text('✅ Setting updated.')
  if text.startswith('/ban ') and len(parts)>=2:
   try:uid=int(parts[1])
   except ValueError:return
   await self.db.users.update_one({'telegram_id':uid},{'$set':{'is_banned':True,'ban_reason':parts[2] if len(parts)>2 else 'Admin action','banned_at':now(),'banned_by':m.from_user.id}});return await m.reply_text('✅ User banned.')
  if text.startswith('/unban ') and len(parts)>=2:
   await self.db.users.update_one({'telegram_id':int(parts[1])},{'$set':{'is_banned':False,'ban_reason':None}});return await m.reply_text('✅ User unbanned.')
  if text.startswith('/tokens ') and len(parts)>=3:
   await self.tokens.change(int(parts[1]),int(parts[2]),'ADMIN_ADD' if int(parts[2])>0 else 'ADMIN_REMOVE','Admin adjustment',earned=int(parts[2])>0,spent=int(parts[2])<0);return await m.reply_text('✅ Token adjustment logged.')
 async def cancel(self,m):
  payment=await self.db.payment_requests.find_one_and_update({'user_id':m.from_user.id,'status':{'$in':['awaiting_payment','awaiting_screenshot']}},{'$set':{'status':'cancelled','updated_at':now()},'$unset':{'active_user_id':''}})
  if payment:return await m.reply_text('✅ Payment request cancelled.')
  if not await self.admin_ok(m.from_user.id):return await m.reply_text('❌ <b>Nothing to cancel</b>')
  result=await self.db.admin_sessions.delete_many({'admin_id':m.from_user.id})
  await m.reply_text('✅ <b>Process cancelled</b>\n<i>Your active admin workflow has been cleared.</i>' if result.deleted_count else 'ℹ️ <b>No active process</b>\n<i>There is nothing to cancel.</i>')
 async def restart(self,m):
  if not await self.admin_ok(m.from_user.id):return await m.reply_text('❌ <b>Access denied</b>')
  await m.reply_text('🔄 <b>Restarting bot…</b>\n<blockquote><i><u>Please wait a few seconds.</u></i></blockquote>')
  await asyncio.sleep(.5)
  os.execv(sys.executable,[sys.executable,*sys.argv])
