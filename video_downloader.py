"""
Inteligentny Video Downloader dla Streamlit
Używa yt-dlp do pobierania wideo z setek serwisów

Kompatybilny ze Streamlit Cloud - wymaga packages.txt z ffmpeg
"""

import streamlit as st
import yt_dlp
import os
import re
import subprocess
from pathlib import Path
import tempfile
import time
from typing import Callable


# === KONFIGURACJA ===

def check_ffmpeg() -> bool:
    """Sprawdza czy ffmpeg jest zainstalowany"""
    try:
        result = subprocess.run(
            ['ffmpeg', '-version'], 
            capture_output=True, 
            text=True,
            timeout=5
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


FFMPEG_AVAILABLE = check_ffmpeg()

# Katalog na pobrane pliki
DOWNLOAD_DIR = Path(tempfile.gettempdir()) / "video_downloads"
DOWNLOAD_DIR.mkdir(exist_ok=True)

# Maksymalny rozmiar pliku (500MB dla Streamlit Cloud)
MAX_FILE_SIZE = 500 * 1024 * 1024


def cleanup_old_files(max_age_seconds: int = 3600):
    """Usuwa pliki starsze niż max_age_seconds"""
    try:
        now = time.time()
        for f in DOWNLOAD_DIR.iterdir():
            if f.is_file() and (now - f.stat().st_mtime) > max_age_seconds:
                f.unlink()
    except Exception:
        pass


# Czyść przy starcie
cleanup_old_files()


# === KONFIGURACJA STRONY ===

st.set_page_config(
    page_title="Video Downloader",
    page_icon="🎬",
    layout="wide"
)

st.markdown("""
<style>
    .stAlert {margin-top: 1rem;}
    .download-box {
        border: 2px dashed #4CAF50;
        border-radius: 10px;
        padding: 20px;
        text-align: center;
        margin: 10px 0;
    }
</style>
""", unsafe_allow_html=True)


# === FUNKCJE POMOCNICZE ===

def format_filesize(size_bytes: int | None) -> str:
    """Formatuje rozmiar pliku"""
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


def get_mime_type(filepath: Path) -> str:
    """Zwraca MIME type na podstawie rozszerzenia"""
    ext = filepath.suffix.lower()
    mime_map = {
        '.mp4': 'video/mp4',
        '.webm': 'video/webm',
        '.mkv': 'video/x-matroska',
        '.avi': 'video/x-msvideo',
        '.mov': 'video/quicktime',
        '.m4a': 'audio/mp4',
        '.mp3': 'audio/mpeg',
        '.opus': 'audio/opus',
        '.ogg': 'audio/ogg',
        '.wav': 'audio/wav',
    }
    return mime_map.get(ext, 'application/octet-stream')


def get_best_formats(formats: list) -> dict:
    """
    Inteligentnie wybiera najlepsze formaty.
    Filtruje śmieci i zwraca sensowne opcje.
    """
    result = {
        'video_audio': [],
        'video_only': [],
        'audio_only': [],
    }
    
    seen_resolutions = set()
    seen_audio = set()
    
    for fmt in formats:
        format_id = fmt.get('format_id', '')
        ext = fmt.get('ext', '')
        filesize = fmt.get('filesize') or fmt.get('filesize_approx')
        
        # Filtruj śmieci
        if not ext or ext in ['mhtml', 'none']:
            continue
        if any(skip in format_id.lower() for skip in ['storyboard', 'thumb', 'poster', 'banner']):
            continue
        if filesize and filesize < 100000:
            continue
        
        vcodec = fmt.get('vcodec', 'none')
        acodec = fmt.get('acodec', 'none')
        has_video = vcodec not in ('none', None)
        has_audio = acodec not in ('none', None)
        
        height = fmt.get('height')
        fps = fmt.get('fps')
        abr = fmt.get('abr')
        tbr = fmt.get('tbr')
        
        format_info = {
            'format_id': format_id,
            'ext': ext,
            'filesize': filesize,
            'filesize_str': format_filesize(filesize),
            'height': height,
            'fps': fps,
            'abr': abr,
            'tbr': tbr,
        }
        
        if has_video and has_audio:
            key = f"{height}p_{ext}"
            if key not in seen_resolutions and height:
                seen_resolutions.add(key)
                format_info['label'] = f"{height}p ({ext.upper()})"
                if fps and fps > 30:
                    format_info['label'] += f" {fps}fps"
                result['video_audio'].append(format_info)
                
        elif has_video and not has_audio:
            key = f"{height}p_{ext}_vo"
            if key not in seen_resolutions and height:
                seen_resolutions.add(key)
                format_info['label'] = f"{height}p video ({ext.upper()})"
                if fps and fps > 30:
                    format_info['label'] += f" {fps}fps"
                result['video_only'].append(format_info)
                
        elif has_audio and not has_video:
            key = f"{abr}_{ext}"
            if key not in seen_audio and ext in ['m4a', 'mp3', 'opus', 'webm', 'aac', 'ogg']:
                seen_audio.add(key)
                format_info['label'] = f"Audio {ext.upper()}"
                if abr:
                    format_info['label'] += f" {int(abr)}kbps"
                result['audio_only'].append(format_info)
    
    # Sortuj malejąco po jakości
    result['video_audio'].sort(key=lambda x: (x.get('height') or 0), reverse=True)
    result['video_only'].sort(key=lambda x: (x.get('height') or 0), reverse=True)
    result['audio_only'].sort(key=lambda x: (x.get('abr') or 0), reverse=True)
    
    # Limituj
    result['video_audio'] = result['video_audio'][:8]
    result['video_only'] = result['video_only'][:5]
    result['audio_only'] = result['audio_only'][:4]
    
    return result


# === FUNKCJE YT-DLP ===

def get_auth_opts(auth_config: dict | None) -> dict:
    """Zwraca opcje yt-dlp dla autoryzacji"""
    if not auth_config or auth_config.get('method') is None:
        return {}
    
    opts = {}
    method = auth_config.get('method')
    
    if method == 'browser':
        opts['cookiesfrombrowser'] = (auth_config['browser'],)
    elif method == 'file':
        opts['cookiefile'] = auth_config['path']
    elif method == 'login':
        opts['username'] = auth_config.get('username')
        opts['password'] = auth_config.get('password')
    
    return opts


@st.cache_data(ttl=300, show_spinner=False)
def extract_video_info(url: str, _auth_config: dict | None = None) -> dict | None:
    """Pobiera informacje o wideo (z cache 5 min)"""
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
        'ignoreerrors': True,
        'socket_timeout': 30,
        **get_auth_opts(_auth_config)
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info:
                return {
                    'title': info.get('title'),
                    'duration': info.get('duration'),
                    'view_count': info.get('view_count'),
                    'upload_date': info.get('upload_date'),
                    'uploader': info.get('uploader') or info.get('channel'),
                    'thumbnail': info.get('thumbnail'),
                    'extractor': info.get('extractor'),
                    'formats': info.get('formats', []),
                    'webpage_url': info.get('webpage_url', url),
                }
    except Exception as e:
        st.error(f"Błąd analizy: {str(e)}")
    return None


def download_video(
    url: str, 
    format_spec: str, 
    output_path: Path,
    merge_to_mp4: bool = False,
    progress_callback: Callable | None = None,
    auth_config: dict | None = None
) -> tuple[bool, str]:
    """Uniwersalna funkcja pobierania"""
    
    def progress_hook(d):
        if progress_callback and d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                progress_callback(downloaded / total, d.get('_percent_str', ''))
    
    ydl_opts = {
        'format': format_spec,
        'outtmpl': str(output_path / '%(title).100s.%(ext)s'),  # Limit nazwy do 100 znaków
        'quiet': True,
        'no_warnings': True,
        'progress_hooks': [progress_hook] if progress_callback else [],
        'socket_timeout': 60,
        'retries': 3,
        **get_auth_opts(auth_config)
    }
    
    if merge_to_mp4 and FFMPEG_AVAILABLE:
        ydl_opts['merge_output_format'] = 'mp4'
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            
            # Sprawdź czy istnieje wersja .mp4 po scaleniu
            if merge_to_mp4 and FFMPEG_AVAILABLE:
                mp4_path = Path(filename).with_suffix('.mp4')
                if mp4_path.exists():
                    filename = str(mp4_path)
            
            return True, filename
    except Exception as e:
        return False, str(e)


def get_format_spec(mode: str) -> str:
    """Zwraca format spec w zależności od trybu i dostępności ffmpeg"""
    
    if mode == 'audio':
        return 'bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio'
    
    if mode == 'best':
        if FFMPEG_AVAILABLE:
            # Najlepsza jakość - scal strumienie
            return 'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best'
        else:
            # Bez ffmpeg - tylko progressive
            return 'best[height<=1080][ext=mp4]/best[height<=720][ext=mp4]/best[ext=mp4]/best[height<=1080]/best'
    
    return mode  # Bezpośredni format_id


# === FUNKCJA OBSŁUGI POBIERANIA Z UI ===

def handle_download(url: str, format_spec: str, is_audio: bool = False):
    """Obsługuje cały proces pobierania z UI"""
    
    # Pobierz auth_config z session_state
    auth_config = st.session_state.get('auth_config', {'method': None})
    
    progress_bar = st.progress(0)
    status_text = st.empty()
    download_container = st.empty()
    
    def update_progress(progress: float, percent_str: str):
        progress_bar.progress(min(progress, 1.0))
        status_text.text(f"Pobieranie: {percent_str}")
    
    # Pobierz
    merge = not is_audio and FFMPEG_AVAILABLE and '+' in format_spec
    success, result = download_video(
        url=url,
        format_spec=format_spec,
        output_path=DOWNLOAD_DIR,
        merge_to_mp4=merge,
        progress_callback=update_progress,
        auth_config=auth_config
    )
    
    if success:
        progress_bar.progress(1.0)
        status_text.text("✅ Gotowe!")
        
        filepath = Path(result)
        if filepath.exists():
            file_size = filepath.stat().st_size
            
            # Ostrzeżenie dla dużych plików
            if file_size > MAX_FILE_SIZE:
                st.warning(f"⚠️ Plik jest duży ({format_filesize(file_size)}). Pobieranie może chwilę potrwać.")
            
            # Przycisk pobierania
            with download_container:
                with open(filepath, 'rb') as f:
                    st.download_button(
                        label=f"💾 Zapisz: {filepath.name} ({format_filesize(file_size)})",
                        data=f,  # Przekazujemy file object, nie f.read()
                        file_name=filepath.name,
                        mime=get_mime_type(filepath),
                        type="primary",
                        use_container_width=True
                    )
        else:
            st.error("Plik nie został znaleziony po pobraniu.")
    else:
        progress_bar.empty()
        status_text.empty()
        st.error(f"Błąd pobierania: {result}")


# === INTERFEJS UŻYTKOWNIKA ===

st.title("🎬 Inteligentny Video Downloader")
st.markdown("Pobieraj wideo z YouTube, Vimeo, Twitter/X, TikTok, TVP VOD i setek innych serwisów")

# Ostrzeżenie o ffmpeg
if not FFMPEG_AVAILABLE:
    with st.expander("⚠️ FFmpeg nie jest zainstalowany", expanded=True):
        st.markdown("""
**Bez FFmpeg możesz pobierać tylko formaty z wbudowanym dźwiękiem (niższa jakość).**

**Instalacja:**
- **Windows:** `winget install FFmpeg`
- **Linux:** `sudo apt install ffmpeg`
- **macOS:** `brew install ffmpeg`
- **Streamlit Cloud:** dodaj `ffmpeg` do `packages.txt`
""")

# Stan sesji
if 'video_info' not in st.session_state:
    st.session_state.video_info = None
if 'formats' not in st.session_state:
    st.session_state.formats = None
if 'last_analyzed_url' not in st.session_state:
    st.session_state.last_analyzed_url = None
if 'auth_config' not in st.session_state:
    st.session_state.auth_config = {'method': None}
if 'analyze_trigger' not in st.session_state:
    st.session_state.analyze_trigger = False


def trigger_analysis():
    """Callback wywoływany po zmianie URL (Enter w polu)"""
    st.session_state.analyze_trigger = True


# Input URL z callbackiem - Enter uruchamia analizę
st.markdown("**🔗 Wklej link do wideo:**")
col_url, col_btn = st.columns([4, 1])

with col_url:
    url = st.text_input(
        "🔗 Wklej link do wideo",
        placeholder="https://www.youtube.com/watch?v=...",
        help="YouTube, Vimeo, Twitter/X, TikTok, Facebook, Instagram, TVP VOD, Dailymotion i wiele innych",
        on_change=trigger_analysis,
        key="url_input",
        label_visibility="collapsed"
    )

with col_btn:
    analyze_clicked = st.button("🔍 Analizuj", type="primary", use_container_width=True)
    if analyze_clicked and url:
        st.session_state.analyze_trigger = True

# === AUTORYZACJA ===
with st.expander("🔐 Logowanie do serwisów (opcjonalne)"):
    st.markdown("""
    Niektóre treści wymagają zalogowania (np. TVP VOD, YouTube age-restricted).
    Możesz użyć cookies z przeglądarki - to najbezpieczniejsza metoda.
    """)
    
    auth_method = st.radio(
        "Metoda autoryzacji",
        ["Brak", "Cookies z przeglądarki", "Plik cookies.txt", "Login i hasło"],
        horizontal=True,
        help="Cookies z przeglądarki to najlepsza opcja - automatycznie używa Twojej sesji"
    )
    
    auth_config = {'method': None}
    
    if auth_method == "Cookies z przeglądarki":
        browser = st.selectbox(
            "Wybierz przeglądarkę",
            ["chrome", "firefox", "edge", "opera", "brave", "chromium", "safari"],
            help="Musisz być zalogowany w tej przeglądarce do serwisu"
        )
        auth_config = {'method': 'browser', 'browser': browser}
        st.info(f"ℹ️ Upewnij się, że jesteś zalogowany w {browser.title()} do serwisu, z którego chcesz pobrać.")
        
    elif auth_method == "Plik cookies.txt":
        cookies_file = st.file_uploader(
            "Wgraj plik cookies.txt",
            type=['txt'],
            help="Eksportuj cookies z przeglądarki używając rozszerzenia (np. 'Get cookies.txt LOCALLY')"
        )
        if cookies_file:
            # Zapisz tymczasowo
            cookies_path = DOWNLOAD_DIR / "cookies.txt"
            cookies_path.write_bytes(cookies_file.read())
            auth_config = {'method': 'file', 'path': str(cookies_path)}
            st.success("✅ Plik cookies załadowany")
        
        with st.popover("Jak wyeksportować cookies?"):
            st.markdown("""
            1. Zainstaluj rozszerzenie **"Get cookies.txt LOCALLY"** w przeglądarce
            2. Wejdź na stronę serwisu i zaloguj się
            3. Kliknij ikonę rozszerzenia → "Export"
            4. Zapisz plik i wgraj tutaj
            """)
            
    elif auth_method == "Login i hasło":
        st.warning("⚠️ Nie zalecane - może nie działać z 2FA i może spowodować blokadę konta")
        col1, col2 = st.columns(2)
        with col1:
            username = st.text_input("Login/Email", key="auth_user")
        with col2:
            password = st.text_input("Hasło", type="password", key="auth_pass")
        if username and password:
            auth_config = {'method': 'login', 'username': username, 'password': password}
    
    # Zapisz w session_state
    st.session_state.auth_config = auth_config

# Uruchom analizę jeśli triggered i URL się zmienił
if st.session_state.analyze_trigger and url and url != st.session_state.last_analyzed_url:
    st.session_state.analyze_trigger = False
    auth_config = st.session_state.get('auth_config', {'method': None})
    
    with st.spinner("Analizuję link..."):
        info = extract_video_info(url, auth_config)
        if info:
            st.session_state.video_info = info
            st.session_state.formats = get_best_formats(info.get('formats', []))
            st.session_state.last_analyzed_url = url
        else:
            st.error("Nie udało się przeanalizować linku. Sprawdź czy URL jest poprawny.")
            st.session_state.video_info = None
            st.session_state.formats = None

# Wyświetl info o wideo
if st.session_state.video_info:
    info = st.session_state.video_info
    formats = st.session_state.formats
    
    st.divider()
    
    # Nagłówek z miniaturką
    col1, col2 = st.columns([1, 2])
    
    with col1:
        if info.get('thumbnail'):
            st.image(info['thumbnail'], use_container_width=True)
    
    with col2:
        st.subheader(info.get('title', 'Nieznany tytuł'))
        
        cols = st.columns(4)
        cols[0].metric("⏱️ Czas", format_duration(info.get('duration')))
        cols[1].metric("👁️ Wyświetlenia", f"{info.get('view_count', 0):,}" if info.get('view_count') else "—")
        cols[2].metric("📅 Data", info.get('upload_date', '—')[:10] if info.get('upload_date') else "—")
        cols[3].metric("🌐 Źródło", info.get('extractor', '?')[:12])
        
        if info.get('uploader'):
            st.caption(f"Autor: **{info['uploader']}**")
    
    st.divider()
    
    # Opcje pobierania
    st.subheader("📥 Pobieranie")
    
    tab1, tab2, tab3 = st.tabs(["🎯 Szybkie", "🎛️ Wybór formatu", "🎵 Audio"])
    
    with tab1:
        if FFMPEG_AVAILABLE:
            st.markdown("Najlepsza jakość do 1080p, format MP4")
        else:
            st.markdown("⚠️ Bez FFmpeg - jakość może być ograniczona")
        
        if st.button("⬇️ Pobierz najlepszą jakość", type="primary", key="dl_best"):
            handle_download(url, get_format_spec('best'))
    
    with tab2:
        if formats['video_audio']:
            st.markdown("**Wideo z dźwiękiem:**")
            
            options = {f"{f['label']} - {f['filesize_str']}": f['format_id'] 
                      for f in formats['video_audio']}
            
            selected = st.selectbox("Wybierz format", list(options.keys()), key="fmt_select")
            
            if st.button("⬇️ Pobierz", key="dl_format"):
                handle_download(url, options[selected])
        else:
            st.info("Brak formatów z wbudowanym dźwiękiem. Użyj 'Szybkie' dla automatycznego scalania.")
            
            if formats['video_only'] and FFMPEG_AVAILABLE:
                st.markdown("**Dostępne formaty video-only (wymagają scalenia):**")
                for f in formats['video_only'][:3]:
                    st.caption(f"• {f['label']}")
    
    with tab3:
        st.markdown("Pobierz tylko ścieżkę dźwiękową")
        
        col1, col2 = st.columns(2)
        
        with col1:
            if st.button("🎵 Najlepsze audio", key="dl_audio_best"):
                handle_download(url, get_format_spec('audio'), is_audio=True)
        
        if formats['audio_only']:
            with col2:
                audio_opts = {f"{f['label']} - {f['filesize_str']}": f['format_id'] 
                            for f in formats['audio_only']}
                selected_audio = st.selectbox("Lub wybierz:", list(audio_opts.keys()), key="audio_select")
                
                if st.button("⬇️ Pobierz", key="dl_audio_fmt"):
                    handle_download(url, audio_opts[selected_audio], is_audio=True)

# Stopka
st.divider()
st.caption("""
**Obsługiwane:** YouTube, Vimeo, Twitter/X, TikTok, Facebook, Instagram, TVP VOD, Polsat, 
Dailymotion, Twitch, Reddit, SoundCloud i [setki innych](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)

⚠️ Używaj odpowiedzialnie. Respektuj prawa autorskie.
""")
