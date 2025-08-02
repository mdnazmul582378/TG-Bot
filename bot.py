import logging
import re
import uuid
import json
import asyncio
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes, ConversationHandler

# লগিং কনফিগারেশন
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO
)
logger = logging.getLogger(__name__)

BOT_TOKEN = "8185949823:AAERrX67_uN0qIOc3qr-fW8QsQo9PPIFa8E"
TARGET_CHANNEL_ID = "-1002833866264"

# অ্যাডমিন আইডি যোগ করো
ADMIN_IDS = [7587009581, 1830818828]

# কনভার্সেশন স্টেট
RECEIVING_POSTS, EDITING_POST_MENU, EDITING_POST_PART = range(3)

# ইউজারের পোস্টগুলো স্টোর করার জন্য
# স্ট্রাকচার: {user_id: {post_id: post_data}}
user_posts = {}

# ইউজার কোন পোস্ট এডিট করছে এবং কোন অংশ এডিট করছে, তা স্টোর করার জন্য
# স্ট্রাকচার: {user_id: {"post_id": "...", "editing_part": "title"|"thumbnail"|"links"|"none", "edit_options_message_id": "..."}}
user_editing_post = {}

def get_main_keyboard():
    # টেলিগ্রাম কিবোর্ড বাটনগুলোকে নতুনভাবে সাজানো হয়েছে
    keyboard = [
        [KeyboardButton("Add Post"), KeyboardButton("Send Posts")],
        [KeyboardButton("Preview"), KeyboardButton("Web App", web_app=WebAppInfo(url="https://mdnazmul582378.github.io/WebApp/web_app.html")), KeyboardButton("Delete All")]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=False)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Hello! I am your post bot. What would you like to do?", reply_markup=get_main_keyboard())

async def add_post_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    if user_id not in user_posts:
        user_posts[user_id] = {}

    message_text = (
        "Please send the post details as a JSON object or an image with a caption.\n"
        'Example for text: {"Tittle": "War 2", "Thumbnail": "https://example.com/thumbnail.jpg", "Watch Now": "https://example.com/watch", "Download HD": "https://example.com/download"}\n'
        "Alternatively, use the 'Telegram Web App' button for an easier input experience."
    )
    await update.message.reply_text(message_text, reply_markup=get_main_keyboard(), parse_mode='HTML')
    return RECEIVING_POSTS

# Web App থেকে ডেটা রিসিভ করার জন্য নতুন হ্যান্ডলার
async def web_app_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    data = update.effective_message.web_app_data.data
    logger.info(f"Received web app data from {user_id}: {data}")

    try:
        post_data_from_webapp = json.loads(data)
        
        post_id = str(uuid.uuid4())
        current_post = {'post_id': post_id, 'preview_message_id': None}
        
        current_post['title'] = post_data_from_webapp.get('title')
        current_post['thumbnail'] = post_data_from_webapp.get('thumbnail')
        current_post['thumbnail_type'] = 'url' if current_post['thumbnail'] else 'none'

        links_raw = post_data_from_webapp.get('links', [])
        current_post['links'] = []
        for link_item in links_raw:
            # HTML থেকে আসা লিংকের ফরম্যাট {name: "...", url: "..."}
            if isinstance(link_item, dict) and 'name' in link_item and 'url' in link_item:
                if link_item['url'].startswith('http://') or link_item['url'].startswith('https://'):
                    current_post['links'].append({'text': link_item['name'], 'url': link_item['url']})
                else:
                    await context.bot.send_message(user_id, f"Warning: Invalid URL for link '{link_item.get('name')}'. It will not be added.")
            else:
                await context.bot.send_message(user_id, f"Warning: Invalid link format for '{link_item}'. It will be skipped.")


        if user_id not in user_posts:
            user_posts[user_id] = {}
        user_posts[user_id][post_id] = current_post
        
        await update.message.reply_text(f"Received {len(user_posts[user_id])} post(s) from web app. Click 'Preview' to see or 'Send Posts' to publish.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS

    except json.JSONDecodeError as e:
        await update.message.reply_text(f"Error processing data from web app: Invalid JSON format. {e}", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS
    except Exception as e:
        await update.message.reply_text(f"An unexpected error occurred while processing web app data: {e}", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS


async def receive_post_details(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    
    if update.message.text:
        if update.message.text.lower() == 'cancel':
            if user_id in user_posts:
                for post_id, post_data in list(user_posts[user_id].items()):
                    if 'preview_message_id' in post_data and post_data['preview_message_id']:
                        try:
                            await context.bot.delete_message(chat_id=user_id, message_id=post_data['preview_message_id'])
                        except Exception as e:
                            print(f"Error deleting preview message during cancel: {e}") 
                del user_posts[user_id]
                if user_id in user_editing_post:
                    del user_editing_post[user_id]
            await update.message.reply_text("Post creation cancelled. All current unsent posts have been discarded.", reply_markup=get_main_keyboard())
            return ConversationHandler.END
        elif update.message.text == "Send Posts":
            await send_post(update, context)
            return ConversationHandler.END
        elif update.message.text == "Preview":
            await preview_posts(update, context)
            return RECEIVING_POSTS
        elif update.message.text == "Delete All":
            await delete_all_posts(update, context)
            return ConversationHandler.END
        
    # এই অংশটি এখন ওয়েব অ্যাপ থেকে ডেটা আসার পরিবর্তে ম্যানুয়াল ইনপুটের জন্য ব্যবহৃত হবে।
    text_data = update.message.caption if update.message.photo else update.message.text

    if text_data:
        try:
            data = json.loads(text_data)
            
            post_id = str(uuid.uuid4())
            current_post = {'post_id': post_id, 'preview_message_id': None}
            
            current_post['title'] = data.get('Tittle')
            
            if update.message.photo:
                file_id = update.message.photo[-1].file_id
                current_post['thumbnail'] = file_id
                current_post['thumbnail_type'] = 'file_id'
            elif 'Thumbnail' in data and data['Thumbnail']:
                current_post['thumbnail'] = data['Thumbnail']
                current_post['thumbnail_type'] = 'url'
            else:
                current_post['thumbnail'] = None
                current_post['thumbnail_type'] = 'none'

            link_keys = [k for k in data if k not in ['Tittle', 'Thumbnail']]
            current_post['links'] = []
            for key in link_keys:
                if isinstance(data[key], str) and (data[key].startswith('http://') or data[key].startswith('https://')):
                    current_post['links'].append({'text': key, 'url': data[key]})
                else:
                    await update.message.reply_text(f"Warning: Link for '{key}' is not a valid URL (must start with http:// or https://). It will not be added as a button for this post.")

            if user_id not in user_posts:
                user_posts[user_id] = {}
            user_posts[user_id][post_id] = current_post
            
            await update.message.reply_text(f"Received {len(user_posts[user_id])} post(s). Send next post or click 'Send Posts', 'Preview' or 'Delete All'.")
            return RECEIVING_POSTS

        except json.JSONDecodeError as e:
            await update.message.reply_text(f"Invalid format. Please ensure the text is a valid JSON object with double quotes for keys and values: {e}\n"
                                            'Example: {"Tittle": "War 2", "Thumbnail": "https://example.com/thumbnail.jpg", "Watch Now": "https://example.com/watch", "Download HD": "https://example.com/download"}', reply_markup=get_main_keyboard())
            return RECEIVING_POSTS
        except Exception as e:
            await update.message.reply_text(f"An unexpected error occurred: {e}\nPlease try again with the correct format.", reply_markup=get_main_keyboard())
            return RECEIVING_POSTS
    else:
        await update.message.reply_text("No text or image found. Please provide the post details as text or as an image with a caption.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS

async def send_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id

    if user_id not in user_posts or not user_posts[user_id]:
        await update.message.reply_text("No posts found to send. Please 'Add Post' first.", reply_markup=get_main_keyboard())
        return

    total_posts = len(user_posts[user_id])
    sending_message = await update.message.reply_text(f"Sending 0 of {total_posts} Posts") # প্রাথমিক মেসেজ

    posts_to_send = list(user_posts[user_id].values())
    sent_count = 0
    
    for i, post_data in enumerate(posts_to_send):
        try:
            title = post_data.get('title', 'No Title')
            thumbnail = post_data.get('thumbnail')
            thumbnail_type = post_data.get('thumbnail_type', 'none')
            links = post_data.get('links', [])

            message_text = f"<b>{title}</b>\n\n"

            inline_keyboard_rows = []
            current_row = []
            for j, link_info in enumerate(links):
                current_row.append(InlineKeyboardButton(link_info['text'], url=link_info['url']))
                if (j + 1) % 2 == 0 or j == len(links) - 1:
                    inline_keyboard_rows.append(current_row)
                    current_row = []
            
            reply_markup = InlineKeyboardMarkup(inline_keyboard_rows)

            if thumbnail and thumbnail_type == 'url':
                await context.bot.send_photo(
                    chat_id=TARGET_CHANNEL_ID,
                    photo=thumbnail,
                    caption=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            elif thumbnail and thumbnail_type == 'file_id':
                await context.bot.send_photo(
                    chat_id=TARGET_CHANNEL_ID,
                    photo=thumbnail,
                    caption=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            else:
                await context.bot.send_message(
                    chat_id=TARGET_CHANNEL_ID,
                    text=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            sent_count += 1
            
            # প্রোগ্রেস আপডেট
            await sending_message.edit_text(f"Sending {sent_count} of {total_posts} Posts Successfully")
            await asyncio.sleep(1) 

        except Exception as e:
            await update.message.reply_text(f"Failed to send post {i+1}. Error: {e}")
            continue
    
    # প্রিভিউ মেসেজ ডিলিট করা
    if user_id in user_posts:
        for post_id, post_data in list(user_posts[user_id].items()):
            if 'preview_message_id' in post_data and post_data['preview_message_id']:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=post_data['preview_message_id'])
                except Exception as e:
                    print(f"Error deleting preview message after sending: {e}")
        del user_posts[user_id]
    if user_id in user_editing_post:
        # এডিট অপশনের মেসেজ ডিলিট করো যদি থাকে
        if "edit_options_message_id" in user_editing_post[user_id]:
            try:
                await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
            except Exception as e:
                logger.error(f"Error deleting edit options message after sending posts: {e}")
        del user_editing_post[user_id]


async def preview_posts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id

    if user_id not in user_posts or not user_posts[user_id]:
        await update.message.reply_text("No posts found to preview. Please 'Add Post' first.", reply_markup=get_main_keyboard())
        return

    if user_id in user_posts:
        for post_id, post_data in list(user_posts[user_id].items()):
            if 'preview_message_id' in post_data and post_data['preview_message_id']:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=post_data['preview_message_id'])
                    user_posts[user_id][post_id]['preview_message_id'] = None
                except Exception as e:
                    print(f"Error deleting old preview message: {e}")


    for post_id, post_data in user_posts[user_id].items():
        try:
            title = post_data.get('title', 'No Title')
            thumbnail = post_data.get('thumbnail')
            thumbnail_type = post_data.get('thumbnail_type', 'none')
            links = post_data.get('links', [])

            message_text = f"<b>{title}</b>\n\n"

            inline_keyboard_rows = []
            current_row = []
            for j, link_info in enumerate(links):
                current_row.append(InlineKeyboardButton(link_info['text'], url=link_info['url']))
                if (j + 1) % 2 == 0 or j == len(links) - 1:
                    inline_keyboard_rows.append(current_row)
                    current_row = []
            
            inline_keyboard_rows.append([
                InlineKeyboardButton("Edit", callback_data=f"edit_post_{post_id}"),
                InlineKeyboardButton("Delete", callback_data=f"delete_post_{post_id}")
            ])
            
            reply_markup = InlineKeyboardMarkup(inline_keyboard_rows)

            sent_message = None
            if thumbnail and thumbnail_type == 'url':
                sent_message = await context.bot.send_photo(
                    chat_id=user_id,
                    photo=thumbnail,
                    caption=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            elif thumbnail and thumbnail_type == 'file_id':
                sent_message = await context.bot.send_photo(
                    chat_id=user_id,
                    photo=thumbnail,
                    caption=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            else:
                await context.bot.send_message(
                    chat_id=user_id,
                    text=message_text,
                    parse_mode='HTML',
                    reply_markup=reply_markup
                )
            
            if sent_message:
                user_posts[user_id][post_id]['preview_message_id'] = sent_message.message_id
            
            await asyncio.sleep(0.5)
        except Exception as e:
            await update.message.reply_text(f"Failed to preview a post. Error: {e}", reply_markup=get_main_keyboard())
            continue
   

async def delete_all_posts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id

    if user_id in user_posts:
        for post_id, post_data in list(user_posts[user_id].items()):
            if 'preview_message_id' in post_data and post_data['preview_message_id']:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=post_data['preview_message_id'])
                except Exception as e:
                    print(f"Error deleting preview message during delete_all_posts: {e}")
        
        del user_posts[user_id]
        if user_id in user_editing_post:
            # এডিট অপশনের মেসেজ ডিলিট করো যদি থাকে
            if "edit_options_message_id" in user_editing_post[user_id]:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
                except Exception as e:
                    logger.error(f"Error deleting edit options message on delete all: {e}")
            del user_editing_post[user_id]
        await update.message.reply_text("All added posts have been cleared.", reply_markup=get_main_keyboard())
    else:
        await update.message.reply_text("No posts to delete.", reply_markup=get_main_keyboard())

async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Sorry, I don't understand that command. Please use 'Add Post', 'Send Posts', 'Preview', or 'Delete All'.", reply_markup=get_main_keyboard())

async def show_edit_options(update: Update, context: ContextTypes.DEFAULT_TYPE, post_id: str) -> int:
    user_id = update.effective_user.id
    if user_id not in user_posts or post_id not in user_posts[user_id]:
        await context.bot.send_message(user_id, "Error: Post not found for editing.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS
    
    keyboard = [
        [InlineKeyboardButton("Edit Title", callback_data=f"edit_part_title_{post_id}")],
        [InlineKeyboardButton("Edit Thumbnail", callback_data=f"edit_part_thumbnail_{post_id}")],
        [InlineKeyboardButton("Edit Links", callback_data=f"edit_part_links_{post_id}")],
        [InlineKeyboardButton("Cancel Edit", callback_data=f"cancel_edit_{post_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    fixed_thumbnail_url = "https://i.ibb.co/3y2PCfy/NarutoS1.jpg"
    fixed_title_suggestion = "Choose what you want to edit for this post." 
    
    message_text = f"<b>{fixed_title_suggestion}</b>"

    sent_message = await context.bot.send_photo( # এখানে মেসেজটা সেভ করছি
        chat_id=user_id,
        photo=fixed_thumbnail_url,
        caption=message_text,
        parse_mode='HTML',
        reply_markup=reply_markup
    )
    
    # এডিট অপশনের মেসেজ আইডি সেভ করে রাখছি
    user_editing_post[user_id]["edit_options_message_id"] = sent_message.message_id
    
    return EDITING_POST_MENU


async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    callback_data = query.data

    if callback_data.startswith("delete_post_"):
        post_id_to_delete = callback_data.replace("delete_post_", "")
        
        if user_id in user_posts and post_id_to_delete in user_posts[user_id]:
            deleted_post = user_posts[user_id][post_id_to_delete]
            
            if 'preview_message_id' in deleted_post and deleted_post['preview_message_id']:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=deleted_post['preview_message_id'])
                except Exception as e:
                    print(f"Error deleting specific preview message: {e}")

            del user_posts[user_id][post_id_to_delete]
            
            if user_id in user_editing_post and user_editing_post[user_id].get("post_id") == post_id_to_delete:
                # এডিট অপশনের মেসেজ ডিলিট করো যদি থাকে
                if "edit_options_message_id" in user_editing_post[user_id]:
                    try:
                        await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
                    except Exception as e:
                        logger.error(f"Error deleting edit options message on delete: {e}")
                del user_editing_post[user_id]

            await query.edit_message_text(f"Post '{deleted_post.get('title', 'Untitled Post')}' has been deleted. Total posts remaining: {len(user_posts[user_id]) if user_id in user_posts else 0}", reply_markup=None)
            await context.bot.send_message(user_id, "Post deleted successfully. You can continue adding or send posts.", reply_markup=get_main_keyboard())
        else:
            await query.edit_message_text("Error: Post not found or already deleted.", reply_markup=None)
            await context.bot.send_message(user_id, "Error: Post not found or already deleted.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS

    elif callback_data.startswith("edit_post_"):
        post_id_to_edit = callback_data.replace("edit_post_", "")
        if user_id in user_posts and post_id_to_edit in user_posts[user_id]:
            # Delete the current preview message from where the 'Edit' button was clicked
            current_preview_message_id = user_posts[user_id][post_id_to_edit].get('preview_message_id')
            if current_preview_message_id:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=current_preview_message_id)
                except Exception as e:
                    print(f"Error deleting preview message for edit: {e}")

            user_editing_post[user_id] = {"post_id": post_id_to_edit, "editing_part": "none"}
            return await show_edit_options(update, context, post_id_to_edit) # Pass post_id to show_edit_options
        else:
            await query.edit_message_text("Error: Post not found or cannot be edited.", reply_markup=None)
            await context.bot.send_message(user_id, "Error: Post not found or cannot be edited.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS

    elif callback_data.startswith("edit_part_title_"):
        post_id = callback_data.replace("edit_part_title_", "")
        user_editing_post[user_id]["editing_part"] = "title"
        # শুধু ক্যাপশন এডিট করা হচ্ছে, ছবি অপরিবর্তিত থাকবে
        try:
            await query.edit_message_caption("Please send the new title for this post.", reply_markup=None)
        except Exception as e:
            logger.error(f"Error editing message caption for title: {e}")
            # যদি caption এডিট করা না যায়, তাহলে আগের মেসেজ ডিলিট করে নতুন টেক্সট মেসেজ পাঠাও
            if query.message:
                try:
                    await query.message.delete()
                except Exception as e_del:
                    logger.error(f"Error deleting message after caption edit failure: {e_del}")
            await context.bot.send_message(user_id, "Please send the new title for this post.")
        return EDITING_POST_PART

    elif callback_data.startswith("edit_part_thumbnail_"):
        post_id = callback_data.replace("edit_part_thumbnail_", "")
        user_editing_post[user_id]["editing_part"] = "thumbnail"
        # শুধু ক্যাপশন এডিট করা হচ্ছে
        try:
            await query.edit_message_caption("Please send the new thumbnail (as a photo or a URL).\n"
                                          "Send 'none' if you want to remove the current thumbnail.", reply_markup=None)
        except Exception as e:
            logger.error(f"Error editing message caption for thumbnail: {e}")
            # যদি caption এডিট করা না যায়, তাহলে আগের মেসেজ ডিলিট করে নতুন টেক্সট মেসেজ পাঠাও
            if query.message:
                try:
                    await query.message.delete()
                except Exception as e_del:
                    logger.error(f"Error deleting message after caption edit failure: {e_del}")
            await context.bot.send_message(user_id, "Please send the new thumbnail (as a photo or a URL).\n"
                                          "Send 'none' if you want to remove the current thumbnail.")
        return EDITING_POST_PART

    elif callback_data.startswith("edit_part_links_"):
        post_id = callback_data.replace("edit_part_links_", "")
        user_editing_post[user_id]["editing_part"] = "links"
        # শুধু ক্যাপশন এডিট করা হচ্ছে
        try:
            await query.edit_message_caption("Please send the updated links as a JSON object like:\n"
                                          '{"Watch Now": "https://new.example.com/watch", "Download": "https://new.example.com/download"}\n'
                                          "To remove all links, send `{}`.", reply_markup=None)
        except Exception as e:
            logger.error(f"Error editing message caption for links: {e}")
            # যদি caption এডিট করা না যায়, তাহলে আগের মেসেজ ডিলিট করে নতুন টেক্সট মেসেজ পাঠাও
            if query.message:
                try:
                    await query.message.delete()
                except Exception as e_del:
                    logger.error(f"Error deleting message after caption edit failure: {e_del}")
            await context.bot.send_message(user_id, "Please send the updated links as a JSON object like:\n"
                                          '{"Watch Now": "https://new.example.com/watch", "Download": "https://new.example.com/download"}\n'
                                          "To remove all links, send `{}`.")
        return EDITING_POST_PART

    elif callback_data.startswith("cancel_edit_"):
        post_id = callback_data.replace("cancel_edit_", "")
        if user_id in user_editing_post:
            # এডিট অপশনের মেসেজটা ডিলিট করো
            if "edit_options_message_id" in user_editing_post[user_id]:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
                except Exception as e:
                    logger.error(f"Error deleting edit options message on cancel: {e}")
            
            del user_editing_post[user_id]
        # মেসেজ ডিলিট করে নতুন মেসেজ পাঠানো হচ্ছে
        if query.message:
            try:
                await query.message.delete()
            except Exception as e:
                logger.error(f"Error deleting message during cancel_edit_: {e}")
        await context.bot.send_message(user_id, "Editing cancelled.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS


async def receive_edited_field(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    
    if user_id not in user_editing_post or not user_editing_post[user_id].get("post_id"):
        await update.message.reply_text("No post selected for editing. Please click 'Edit' on a preview first.", reply_markup=get_main_keyboard())
        return ConversationHandler.END

    post_id_to_edit = user_editing_post[user_id]["post_id"]
    editing_part = user_editing_post[user_id]["editing_part"]

    if update.message.text and update.message.text.lower() == 'cancel':
        if user_id in user_editing_post: 
            # এডিট অপশনের মেসেজ ডিলিট করো
            if "edit_options_message_id" in user_editing_post[user_id]:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
                except Exception as e:
                    logger.error(f"Error deleting edit options message on cancel during receive_edited_field: {e}")
            del user_editing_post[user_id]
        await update.message.reply_text("Editing cancelled.", reply_markup=get_main_keyboard())
        return RECEIVING_POSTS
    
    if user_id not in user_posts or post_id_to_edit not in user_posts[user_id]:
        await update.message.reply_text("Error: Original post not found. Editing cancelled.", reply_markup=get_main_keyboard())
        if user_id in user_editing_post: 
            # এডিট অপশনের মেসেজ ডিলিট করো
            if "edit_options_message_id" in user_editing_post[user_id]:
                try:
                    await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
                except Exception as e:
                    logger.error(f"Error deleting edit options message on post not found: {e}")
            del user_editing_post[user_id]
        return RECEIVING_POSTS

    current_post = user_posts[user_id][post_id_to_edit]

    try:
        if editing_part == "title":
            new_title = update.message.text
            if new_title:
                current_post['title'] = new_title
                await update.message.reply_text(f"Title updated to: '{new_title}'", reply_markup=get_main_keyboard())
            else:
                await update.message.reply_text("No title provided. Please send the new title.", reply_markup=get_main_keyboard())
                return EDITING_POST_PART
        
        elif editing_part == "thumbnail":
            if update.message.photo:
                file_id = update.message.photo[-1].file_id
                current_post['thumbnail'] = file_id
                current_post['thumbnail_type'] = 'file_id'
                await update.message.reply_text("Thumbnail updated with the new photo.", reply_markup=get_main_keyboard())
            elif update.message.text and (update.message.text.startswith('http://') or update.message.text.startswith('https://')):
                current_post['thumbnail'] = update.message.text
                current_post['thumbnail_type'] = 'url'
                await update.message.reply_text("Thumbnail updated with the new URL.", reply_markup=get_main_keyboard())
            elif update.message.text and update.message.text.lower() == 'none':
                current_post['thumbnail'] = None
                current_post['thumbnail_type'] = 'none'
                await update.message.reply_text("Thumbnail removed.", reply_markup=get_main_keyboard())
            else:
                await update.message.reply_text("Invalid input for thumbnail. Please send a photo, a valid URL, or 'none'.", reply_markup=get_main_keyboard())
                return EDITING_POST_PART

        elif editing_part == "links":
            text_data = update.message.text
            if text_data:
                try:
                    updated_links_data = json.loads(text_data)
                    new_links = []
                    for key, value in updated_links_data.items():
                        if isinstance(value, str) and (value.startswith('http://') or value.startswith('https://')):
                            new_links.append({'text': key, 'url': value})
                        else:
                            await update.message.reply_text(f"Warning: Link for '{key}' is not a valid URL (must start with http:// or https://). It will not be added as a button for this post.")
                    current_post['links'] = new_links
                    await update.message.reply_text("Links updated successfully.", reply_markup=get_main_keyboard())
                except json.JSONDecodeError as e:
                    await update.message.reply_text(f"Invalid JSON format for links: {e}\nPlease send links in correct JSON format.", reply_markup=get_main_keyboard())
                    return EDITING_POST_PART
            else:
                await update.message.reply_text("No text found for links. Please send the updated links as JSON.", reply_markup=get_main_keyboard())
                return EDITING_POST_PART
        
        # এডিট অপশনের মেসেজটা ডিলিট করো
        if user_id in user_editing_post and "edit_options_message_id" in user_editing_post[user_id]:
            try:
                await context.bot.delete_message(chat_id=user_id, message_id=user_editing_post[user_id]["edit_options_message_id"])
            except Exception as e:
                print(f"Error deleting edit options message: {e}")

        del user_editing_post[user_id]
        await preview_posts(update, context) # সব ডিলিট হয়ে আপডেট প্রিভিউ আসবে
        return RECEIVING_POSTS

    except Exception as e:
        await update.message.reply_text(f"An unexpected error occurred during update: {e}\nPlease try again.", reply_markup=get_main_keyboard())
        return EDITING_POST_PART

def main() -> None:
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))

    # Web App ডেটা হ্যান্ডেল করার জন্য নতুন হ্যান্ডলার
    application.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, web_app_data))

    conv_handler = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^Add Post$"), add_post_entry)],
        states={
            RECEIVING_POSTS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND | filters.PHOTO, receive_post_details),
                MessageHandler(filters.Regex("^Send Posts$"), send_post),
                MessageHandler(filters.Regex("^Preview$"), preview_posts),
                MessageHandler(filters.Regex("^Delete All$"), delete_all_posts),
                CallbackQueryHandler(button_callback_handler),
            ],
            EDITING_POST_MENU: [
                CallbackQueryHandler(button_callback_handler),
            ],
            EDITING_POST_PART: [
                MessageHandler(filters.TEXT & ~filters.COMMAND | filters.PHOTO, receive_edited_field),
                CallbackQueryHandler(button_callback_handler),
            ]
        },
        fallbacks=[
            MessageHandler(filters.Regex("^cancel$"), receive_post_details),
            CallbackQueryHandler(button_callback_handler),
            MessageHandler(filters.TEXT & ~filters.COMMAND, unknown)
        ]
    )
    application.add_handler(conv_handler)

    application.add_handler(MessageHandler(filters.Regex("^Send Posts$"), send_post))
    application.add_handler(MessageHandler(filters.Regex("^Preview$"), preview_posts))
    application.add_handler(MessageHandler(filters.Regex("^Delete All$"), delete_all_posts))
    application.add_handler(CallbackQueryHandler(button_callback_handler))
    
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown))

    print("Bot is running")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()