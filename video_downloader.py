"""
Inteligentny Video Downloader dla Streamlit
Używa yt-dlp do pobierania wideo z setek serwisów
"""

import streamlit as st
import yt_dlp
import os
import re
import json
from pathlib import Path
from datetime import datetime
import tempfile
import shutil

# Konfiguracja strony
st.set_page_config(
    page_title="Video Downloader",
    page_icon="🎬",
    layout="wide"
)

# Style CSS
st.markdown("""
<style>
    .stAlert {margin-top: 1rem;}
    .download-info {
        background-color: #1e1e1e;
        padding: 1rem;
        border-radius: 0.5rem;
        margin: 1rem 0;
    }
    .format-card {
        border: 1px solid #333;
        padding: 0.8rem;
        border-radius: 0.5rem;
        margin: 0.5rem 0;
    }
</style>
""", unsafe_allow_html=True)

# Katalog na pobrane pliki
DOWNLOAD_DIR = Path(tempfile.gettempdir()) / "video_downloads"
DOWNLOAD_DIR.mkdir(exist_ok=True)


def clean_filename(filename: str) -> str:
    """Czyści nazwę pliku z niedozwolonych znaków"""
    # Usuń znaki niedozwolone w nazwach plików
    cleaned = re.sub(r'[<>:"/\\|?*]', '', filename)
    # Ogranicz długość
    if len(cleaned) > 200:
        cleaned = cleaned[:200]
    return cleaned.strip()


def format_filesize(size_bytes: int | None) -> str:
    """Formatuje rozmiar pliku do czytelnej postaci"""
    if size_bytes is None:
        return "nieznany"
    
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def format_duration(seconds: int | None) -> str:
    """Formatuje czas trwania"""
    if seconds is None:
        return "nieznany"
    
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def get_best_formats(formats: list) -> dict:
    """
    Inteligentnie wybiera najlepsze formaty do pobrania.
    Filtruje śmieci, reklamy, banery i zwraca sensowne opcje.
    """
    result = {
        'video_audio': [],  # Pliki z video+audio razem
        'video_only': [],   # Tylko video (do scalenia)
        'audio_only': [],   # Tylko audio
    }
    
    seen_resolutions = set()
    seen_audio_bitrates = set()
    
    for fmt in formats:
        format_id = fmt.get('format_id', '')
        ext = fmt.get('ext', '')
        filesize = fmt.get('filesize') or fmt.get('filesize_approx')
        
        # Filtruj śmieci
        # Pomijaj formaty bez rozszerzenia lub z podejrzanymi ID
        if not ext or ext in ['mhtml', 'none']:
            continue
        
        # Pomijaj formaty reklamowe/storyboardy
        if any(skip in format_id.lower() for skip in ['storyboard', 'thumb', 'poster', 'banner']):
            continue
        
        # Pomijaj bardzo małe pliki (prawdopodobnie miniatury)
        if filesize and filesize < 100000:  # < 100KB
            continue
        
        vcodec = fmt.get('vcodec', 'none')
        acodec = fmt.get('acodec', 'none')
        
        has_video = vcodec != 'none' and vcodec is not None
        has_audio = acodec != 'none' and acodec is not None
        
        height = fmt.get('height')
        width = fmt.get('width')
        fps = fmt.get('fps')
        abr = fmt.get('abr')  # audio bitrate
        tbr = fmt.get('tbr')  # total bitrate
        
        format_info = {
            'format_id': format_id,
            'ext': ext,
            'filesize': filesize,
            'filesize_str': format_filesize(filesize),
            'vcodec': vcodec if has_video else None,
            'acodec': acodec if has_audio else None,
            'height': height,
            'width': width,
            'fps': fps,
            'abr': abr,
            'tbr': tbr,
        }
        
        if has_video and has_audio:
            # Pełne wideo z dźwiękiem - najlepsze opcje
            resolution_key = f"{height}p_{ext}"
            if resolution_key not in seen_resolutions and height:
                seen_resolutions.add(resolution_key)
                format_info['label'] = f"{height}p ({ext.upper()})"
                if fps and fps > 30:
                    format_info['label'] += f" {fps}fps"
                result['video_audio'].append(format_info)
                
        elif has_video and not has_audio:
            # Tylko wideo
            resolution_key = f"{height}p_{ext}_video"
            if resolution_key not in seen_resolutions and height:
                seen_resolutions.add(resolution_key)
                format_info['label'] = f"{height}p video ({ext.upper()})"
                if fps and fps > 30:
                    format_info['label'] += f" {fps}fps"
                result['video_only'].append(format_info)
                
        elif has_audio and not has_video:
            # Tylko audio
            audio_key = f"{abr}_{ext}_audio"
            if audio_key not in seen_audio_bitrates and ext in ['m4a', 'mp3', 'opus', 'webm', 'aac']:
                seen_audio_bitrates.add(audio_key)
                format_info['label'] = f"Audio {ext.upper()}"
                if abr:
                    format_info['label'] += f" {int(abr)}kbps"
                result['audio_only'].append(format_info)
    
    # Sortuj po jakości (malejąco)
    result['video_audio'].sort(key=lambda x: (x.get('height') or 0, x.get('tbr') or 0), reverse=True)
    result['video_only'].sort(key=lambda x: (x.get('height') or 0, x.get('tbr') or 0), reverse=True)
    result['audio_only'].sort(key=lambda x: x.get('abr') or 0, reverse=True)
    
    # Ogranicz liczbę opcji
    result['video_audio'] = result['video_audio'][:8]
    result['video_only'] = result['video_only'][:5]
    result['audio_only'] = result['audio_only'][:4]
    
    return result


def extract_video_info(url: str) -> dict | None:
    """Pobiera informacje o wideo bez pobierania pliku"""
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
        'ignoreerrors': True,
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            return info
    except Exception as e:
        st.error(f"Błąd podczas analizy URL: {str(e)}")
        return None


def download_video(url: str, format_id: str, output_path: Path, progress_callback=None) -> tuple[bool, str]:
    """Pobiera wideo w wybranym formacie"""
    
    def progress_hook(d):
        if progress_callback and d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                progress_callback(downloaded / total, d.get('_percent_str', ''))
    
    ydl_opts = {
        'format': format_id,
        'outtmpl': str(output_path / '%(title)s.%(ext)s'),
        'quiet': True,
        'no_warnings': True,
        'progress_hooks': [progress_hook] if progress_callback else [],
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            return True, filename
    except Exception as e:
        return False, str(e)


def download_best_quality(url: str, output_path: Path, audio_only: bool = False, progress_callback=None) -> tuple[bool, str]:
    """Pobiera wideo w najlepszej jakości (automatyczny wybór)"""
    
    def progress_hook(d):
        if progress_callback and d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                progress_callback(downloaded / total, d.get('_percent_str', ''))
    
    if audio_only:
        format_spec = 'bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio'
    else:
        # Preferuj formaty z video+audio, potem scal najlepsze
        format_spec = 'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best'
    
    ydl_opts = {
        'format': format_spec,
        'outtmpl': str(output_path / '%(title)s.%(ext)s'),
        'quiet': True,
        'no_warnings': True,
        'progress_hooks': [progress_hook] if progress_callback else [],
        'merge_output_format': 'mp4' if not audio_only else None,
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            # Popraw rozszerzenie jeśli było scalanie
            if not audio_only and not filename.endswith('.mp4'):
                mp4_path = Path(filename).with_suffix('.mp4')
                if mp4_path.exists():
                    filename = str(mp4_path)
            return True, filename
    except Exception as e:
        return False, str(e)


# === INTERFEJS UŻYTKOWNIKA ===

st.title("🎬 Inteligentny Video Downloader")
st.markdown("Pobieraj wideo z YouTube, Vimeo, Twitter/X, TikTok, i setek innych serwisów")

# Input URL
url = st.text_input(
    "🔗 Wklej link do wideo",
    placeholder="https://www.youtube.com/watch?v=...",
    help="Obsługiwane: YouTube, Vimeo, Twitter/X, TikTok, Facebook, Instagram, Dailymotion, i wiele innych"
)

# Stan sesji
if 'video_info' not in st.session_state:
    st.session_state.video_info = None
if 'formats' not in st.session_state:
    st.session_state.formats = None

# Analiza URL
if url:
    col1, col2 = st.columns([1, 4])
    
    with col1:
        analyze_btn = st.button("🔍 Analizuj", type="primary", use_container_width=True)
    
    if analyze_btn:
        with st.spinner("Analizuję link..."):
            info = extract_video_info(url)
            
            if info:
                st.session_state.video_info = info
                st.session_state.formats = get_best_formats(info.get('formats', []))
                st.rerun()
            else:
                st.error("Nie udało się przeanalizować linku. Sprawdź czy URL jest poprawny.")

# Wyświetl informacje o wideo
if st.session_state.video_info:
    info = st.session_state.video_info
    formats = st.session_state.formats
    
    st.divider()
    
    # Info o wideo
    col1, col2 = st.columns([1, 2])
    
    with col1:
        thumbnail = info.get('thumbnail')
        if thumbnail:
            st.image(thumbnail, use_container_width=True)
    
    with col2:
        st.subheader(info.get('title', 'Nieznany tytuł'))
        
        # Metadane
        meta_cols = st.columns(4)
        with meta_cols[0]:
            st.metric("⏱️ Czas", format_duration(info.get('duration')))
        with meta_cols[1]:
            st.metric("👁️ Wyświetlenia", f"{info.get('view_count', 0):,}" if info.get('view_count') else "—")
        with meta_cols[2]:
            st.metric("📅 Data", info.get('upload_date', '—')[:10] if info.get('upload_date') else "—")
        with meta_cols[3]:
            st.metric("🌐 Źródło", info.get('extractor', 'nieznane')[:15])
        
        uploader = info.get('uploader') or info.get('channel')
        if uploader:
            st.caption(f"Autor: **{uploader}**")
    
    st.divider()
    
    # Opcje pobierania
    st.subheader("📥 Opcje pobierania")
    
    tab1, tab2, tab3 = st.tabs(["🎯 Szybkie pobieranie", "🎛️ Wybierz format", "🎵 Tylko audio"])
    
    with tab1:
        st.markdown("Automatycznie wybierze najlepszą jakość (max 1080p, format MP4)")
        
        if st.button("⬇️ Pobierz najlepszą jakość", type="primary", key="download_best"):
            progress_bar = st.progress(0)
            status_text = st.empty()
            
            def update_progress(progress, percent_str):
                progress_bar.progress(progress)
                status_text.text(f"Pobieranie: {percent_str}")
            
            with st.spinner("Pobieranie..."):
                success, result = download_best_quality(url, DOWNLOAD_DIR, progress_callback=update_progress)
                
                if success:
                    progress_bar.progress(1.0)
                    status_text.text("✅ Pobrano!")
                    
                    filepath = Path(result)
                    if filepath.exists():
                        with open(filepath, 'rb') as f:
                            st.download_button(
                                label=f"💾 Zapisz: {filepath.name}",
                                data=f.read(),
                                file_name=filepath.name,
                                mime="video/mp4",
                                type="primary"
                            )
                else:
                    st.error(f"Błąd pobierania: {result}")
    
    with tab2:
        if formats['video_audio']:
            st.markdown("**🎬 Wideo z dźwiękiem:**")
            
            format_options = {f"{fmt['label']} - {fmt['filesize_str']}": fmt['format_id'] 
                           for fmt in formats['video_audio']}
            
            selected_format = st.selectbox(
                "Wybierz jakość",
                options=list(format_options.keys()),
                key="format_select"
            )
            
            if st.button("⬇️ Pobierz wybrany format", key="download_selected"):
                format_id = format_options[selected_format]
                
                progress_bar = st.progress(0)
                status_text = st.empty()
                
                def update_progress(progress, percent_str):
                    progress_bar.progress(progress)
                    status_text.text(f"Pobieranie: {percent_str}")
                
                with st.spinner("Pobieranie..."):
                    success, result = download_video(url, format_id, DOWNLOAD_DIR, progress_callback=update_progress)
                    
                    if success:
                        progress_bar.progress(1.0)
                        status_text.text("✅ Pobrano!")
                        
                        filepath = Path(result)
                        if filepath.exists():
                            with open(filepath, 'rb') as f:
                                mime_type = "video/mp4" if filepath.suffix == '.mp4' else "video/webm"
                                st.download_button(
                                    label=f"💾 Zapisz: {filepath.name}",
                                    data=f.read(),
                                    file_name=filepath.name,
                                    mime=mime_type,
                                    type="primary"
                                )
                    else:
                        st.error(f"Błąd pobierania: {result}")
        else:
            st.info("Brak formatów wideo z dźwiękiem. Użyj 'Szybkie pobieranie' aby automatycznie scalić strumienie.")
    
    with tab3:
        st.markdown("Pobierz tylko ścieżkę dźwiękową")
        
        if formats['audio_only']:
            audio_options = {f"{fmt['label']} - {fmt['filesize_str']}": fmt['format_id'] 
                          for fmt in formats['audio_only']}
            
            selected_audio = st.selectbox(
                "Wybierz format audio",
                options=list(audio_options.keys()),
                key="audio_select"
            )
            
            col1, col2 = st.columns(2)
            
            with col1:
                if st.button("⬇️ Pobierz wybrane audio", key="download_audio_selected"):
                    format_id = audio_options[selected_audio]
                    
                    progress_bar = st.progress(0)
                    status_text = st.empty()
                    
                    def update_progress(progress, percent_str):
                        progress_bar.progress(progress)
                        status_text.text(f"Pobieranie: {percent_str}")
                    
                    with st.spinner("Pobieranie..."):
                        success, result = download_video(url, format_id, DOWNLOAD_DIR, progress_callback=update_progress)
                        
                        if success:
                            progress_bar.progress(1.0)
                            status_text.text("✅ Pobrano!")
                            
                            filepath = Path(result)
                            if filepath.exists():
                                with open(filepath, 'rb') as f:
                                    st.download_button(
                                        label=f"💾 Zapisz: {filepath.name}",
                                        data=f.read(),
                                        file_name=filepath.name,
                                        mime="audio/mpeg",
                                        type="primary"
                                    )
                        else:
                            st.error(f"Błąd pobierania: {result}")
            
            with col2:
                if st.button("🎵 Najlepsze audio (auto)", key="download_audio_best"):
                    progress_bar = st.progress(0)
                    status_text = st.empty()
                    
                    def update_progress(progress, percent_str):
                        progress_bar.progress(progress)
                        status_text.text(f"Pobieranie: {percent_str}")
                    
                    with st.spinner("Pobieranie..."):
                        success, result = download_best_quality(url, DOWNLOAD_DIR, audio_only=True, progress_callback=update_progress)
                        
                        if success:
                            progress_bar.progress(1.0)
                            status_text.text("✅ Pobrano!")
                            
                            filepath = Path(result)
                            if filepath.exists():
                                with open(filepath, 'rb') as f:
                                    st.download_button(
                                        label=f"💾 Zapisz: {filepath.name}",
                                        data=f.read(),
                                        file_name=filepath.name,
                                        mime="audio/mpeg",
                                        type="primary"
                                    )
                        else:
                            st.error(f"Błąd pobierania: {result}")
        else:
            if st.button("🎵 Pobierz najlepsze audio", key="download_audio_best_fallback"):
                progress_bar = st.progress(0)
                status_text = st.empty()
                
                def update_progress(progress, percent_str):
                    progress_bar.progress(progress)
                    status_text.text(f"Pobieranie: {percent_str}")
                
                with st.spinner("Pobieranie..."):
                    success, result = download_best_quality(url, DOWNLOAD_DIR, audio_only=True, progress_callback=update_progress)
                    
                    if success:
                        progress_bar.progress(1.0)
                        status_text.text("✅ Pobrano!")
                        
                        filepath = Path(result)
                        if filepath.exists():
                            with open(filepath, 'rb') as f:
                                st.download_button(
                                    label=f"💾 Zapisz: {filepath.name}",
                                    data=f.read(),
                                    file_name=filepath.name,
                                    mime="audio/mpeg",
                                    type="primary"
                                )
                    else:
                        st.error(f"Błąd pobierania: {result}")

# Stopka
st.divider()
st.caption("""
**Obsługiwane serwisy:** YouTube, Vimeo, Twitter/X, TikTok, Facebook, Instagram, Dailymotion, 
Twitch, Reddit, SoundCloud, Bandcamp, i [wiele innych](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)

⚠️ Używaj odpowiedzialnie. Respektuj prawa autorskie i warunki użytkowania serwisów.
""")
