import os
import uuid
import re
from flask import Flask, request, jsonify, send_file, after_this_request
from flask_cors import CORS
import yt_dlp

app = Flask(__name__)
CORS(app)

DOWNLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'downloads')
os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)

# In-memory status logs container
progress_logs = {}

def log_hook(d):
    video_id = d.get('info_dict', {}).get('id', 'unknown')
    status = d.get('status')
    if status == 'downloading':
        percent = d.get('_percent_str', '0.0%').strip()
        speed = d.get('_speed_str', 'N/A').strip()
        progress_logs[video_id] = f"Downloading: {percent} at {speed}"
    elif status == 'finished':
        progress_logs[video_id] = "Processing media blocks..."

def get_best_matching_format(formats, target_resolution):
    video_only = []
    combined = []
    for f in formats:
        if f.get('vcodec') != 'none' and f.get('height') == target_resolution:
            if f.get('acodec') != 'none':
                combined.append(f['format_id'])
            else:
                video_only.append(f['format_id'])
    if combined:
        return combined[0]
    elif video_only:
        return f"{video_only[0]}+bestaudio/best"
    return "best"

@app.route('/')
def home():
    return send_file(os.path.join(os.path.dirname(__file__), 'index.html'))

@app.route('/<path:filename>')
def serve_static(filename):
    return send_file(os.path.join(os.path.dirname(__file__), filename))

@app.route('/info', methods=['POST'])
def get_video_info():
    data = request.json
    url = data.get('url')
    if not url:
        return jsonify({'error': 'URL is required'}), 400
        
    ydl_opts = {
        'extract_flat': 'in_playlist',
        'skip_download': True,
        'quiet': True,
        'extractor_args': {'youtube': {'player_client': ['android', 'web']}}
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            # Handle Playlist Structure Extraction
            if 'entries' in info:
                playlist_videos = []
                for entry in info['entries']:
                    if entry:
                        playlist_videos.append({
                            'id': entry.get('id'),
                            'title': entry.get('title'),
                            'url': entry.get('url') or f"https://www.youtube.com/watch?v={entry.get('id')}"
                        })
                return jsonify({
                    'is_playlist': True,
                    'playlist_title': info.get('title', 'Playlist'),
                    'videos': playlist_videos
                })
            
            # Handle Single Video Extraction
            formats = info.get('formats', [])
            available_resolutions = set()
            for f in formats:
                height = f.get('height')
                if height: available_resolutions.add(int(height))
            
            res_mapping = {360: '360p', 480: '480p', 720: '720p', 1080: '1080p', 1440: '1440p', 2160: '4K'}
            supported_options = []
            for res in sorted(list(available_resolutions)):
                if res in res_mapping:
                    supported_options.append(res_mapping[res])
            if not supported_options: supported_options = ['720p', '360p']

            return jsonify({
                'is_playlist': False,
                'id': info.get('id'),
                'title': info.get('title', 'Media File'),
                'thumbnail': info.get('thumbnail') or 'images/logo.png',
                'author': info.get('uploader', 'External Stream'),
                'duration': info.get('duration', 0),
                'formats': supported_options
            })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/status/<video_id>', methods=['GET'])
def get_status(video_id):
    return jsonify({'status': progress_logs.get(video_id, "Initializing extraction pipeline...")})

@app.route('/download', methods=['POST'])
def download_video():
    data = request.json
    url = data.get('url')
    chosen_format = data.get('format', '')
    video_id = data.get('id', 'unknown')
    start_time = data.get('start_time')  # Optional trimming parameters
    end_time = data.get('end_time')      # Optional trimming parameters
    
    if not url:
        return jsonify({'error': 'URL is required'}), 400
        
    unique_id = str(uuid.uuid4())
    output_template = os.path.join(DOWNLOAD_FOLDER, f"{unique_id}.%(ext)s")
    
    ydl_opts = {
        'outtmpl': output_template,
        'quiet': True,
        'progress_hooks': [log_hook],
    }

    # Apply Cloud Media Trimming Arguments via FFmpeg if specified
    if start_time is not None and end_time is not None:
        ydl_opts.update({
            'external_downloader': 'ffmpeg',
            'external_downloader_args': {
                'ffmpeg_i': ['-ss', str(start_time), '-to', str(end_time)]
            }
        })
    
    # Process Custom Audio Bitrates and File Containers
    if chosen_format == 'mp3_320':
        ydl_opts.update({
            'format': 'bestaudio/best',
            'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '320'}]
        })
    elif chosen_format == 'mp3_192':
        ydl_opts.update({
            'format': 'bestaudio/best',
            'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}]
        })
    elif chosen_format == 'wav':
        ydl_opts.update({
            'format': 'bestaudio/best',
            'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'wav'}]
        })
    elif chosen_format == 'video_muted':
        ydl_opts.update({'format': 'bestvideo', 'merge_output_format': 'mp4'})
    else:
        # Standard Resolution Matching Flow
        res_map = {'360p': 360, '480p': 480, '720p': 720, '1080p': 1080, '1440p': 1440, '4K': 2160}
        res_height = res_map.get(chosen_format, 720)
        try:
            with yt_dlp.YoutubeDL({'quiet': True}) as ydl:
                info = ydl.extract_info(url, download=False)
                ydl_opts['format'] = get_best_matching_format(info.get('formats', []), res_height)
                ydl_opts['merge_output_format'] = 'mp4'
        except Exception:
            ydl_opts['format'] = f"bestvideo[height={res_height}]+bestaudio/best"
            ydl_opts['merge_output_format'] = 'mp4'

    try:
        progress_logs[video_id] = "Connecting to source stream..."
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            
            if 'mp3' in chosen_format:
                filename = os.path.splitext(filename)[0] + '.mp3'
            elif chosen_format == 'wav':
                filename = os.path.splitext(filename)[0] + '.wav'
            elif not os.path.exists(filename):
                base_path = os.path.splitext(filename)[0]
                if os.path.exists(f"{base_path}.mp4"): filename = f"{base_path}.mp4"

        clean_title = "".join([c for c in info.get('title', 'download') if c.isalnum() or c in ' -_']).strip()
        file_extension = os.path.splitext(filename)[1]
        display_name = f"{clean_title}{file_extension}"

        @after_this_request
        def remove_file(response):
            try:
                if os.path.exists(filename): os.remove(filename)
                if video_id in progress_logs: del progress_logs[video_id]
            except Exception: pass
            return response

        return send_file(filename, as_attachment=True, download_name=display_name)

    except Exception as e:
        if video_id in progress_logs: del progress_logs[video_id]
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
