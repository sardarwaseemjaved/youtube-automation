import google.generativeai as genai
from dotenv import load_dotenv
import os
try:
    # Pillow >= 10.0.0 deprecated ANTIALIAS in favor of LANCZOS
    from PIL import Image
    if not hasattr(Image, 'ANTIALIAS'):
        Image.ANTIALIAS = Image.Resampling.LANCZOS
except (AttributeError, ImportError):
    # Let moviepy handle it if Pillow is not installed or is an older version.
    pass
from gtts import gTTS
from moviepy.editor import VideoFileClip, AudioFileClip, concatenate_videoclips, TextClip, CompositeVideoClip, ColorClip
from moviepy.video.fx import all as vfx
from moviepy.config import change_settings
from pexels_api import API
import math
import re
import requests
from collections import Counter

# Load environment variables
load_dotenv()
print("✅ Environment variables loaded.")

# If you have ImageMagick installed, you can point to its binary here.
# This is required for creating TextClips on some systems.
change_settings({"IMAGEMAGICK_BINARY": "/opt/homebrew/bin/magick"})

def generate_script(topic):
    """Generates a video script using Gemini."""
    print("🤖 Generating script...")
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"), transport='rest')
    # Try the intended model; if it's not available for your API key/account
    # we'll list available models so you can pick a supported one.
    try:
        model = genai.GenerativeModel('gemini-2.5-flash')
    except Exception:
        model = None

    prompt = f"""
    Create a short, engaging YouTube video script about '{topic}'.
    The script should be around 150-200 words.
    Structure it into a few short paragraphs.
    At the end of each paragraph, suggest a search term for a background video on a new line, like this:
    [search: flying eagle]
    Make sure the search terms are simple and likely to yield good video results.
    Do not include any other text after the last search term.
    """
    
    try:
        print(f"   -> Sending request to Gemini API with topic: '{topic}'")
        response = model.generate_content(prompt)
        print("   ✅ Script received successfully from Gemini API.")
        print("      --- Gemini Response ---")
        print(response.text)
        print("      -----------------------")
        return response.text
    except Exception as e:
        print(f"   ❌ Error generating script: {e}")
        # Attempt to list available models to help debugging
        try:
            print("🔎 Fetching available models for your API key...")
            models = genai.list_models()
            print("Available models:")
            for m in models:
                # model objects may be simple dicts or objects depending on client version
                try:
                    name = m.name if hasattr(m, 'name') else m.get('name')
                except Exception:
                    name = str(m)
                print(" -", name)
        except Exception as list_err:
            print(f"Could not list models: {list_err}")

        print("\nTip: Update the model name in the script to a supported one from the list above if needed.")
        return None

def download_video_for_term(term, index):
    """Downloads a single video clip from Pexels for a given search term.

    This version requests multiple candidates and scores them against the
    segment text keywords to increase relevance.
    """
    print(f"   -> Searching for '{term}'...")
    pexels_key = os.getenv("PEXELS_API_KEY")
    pexels_api = API(os.getenv("PEXELS_API_KEY"))
    try:
        # Some versions of pexels_api accept a `type_` kwarg, others don't.
        # Request multiple candidates so we can pick the most relevant one
        try:
            print("      -> Sending request via pexels-api library: search(term='{}', page=1, results_per_page=5, type_='videos')".format(term))
            pexels_api.search(term, page=1, results_per_page=5, type_='videos')
        except TypeError:
            pexels_api.search(term, page=1, results_per_page=5)

        videos = pexels_api.get_entries()
        if not videos:
            raise Exception("No videos found on Pexels.")

        # Choose best candidate heuristically: prefer HD and higher resolution, and prefer ones whose URL or image fields
        # contain keywords from the search term.
        keywords = [w.lower() for w in re.findall(r"\w+", term) if len(w) > 2]
        best = None
        best_score = -1

        for v in videos:
            # Estimate best video file
            vf = None
            try:
                candidates = sorted(v.video_files, key=lambda x: getattr(x, 'width', 0), reverse=True)
                vf = candidates[0]
            except Exception:
                vf = None

            score = 0
            try:
                text_fields = ' '.join([str(getattr(v, 'url', '')), str(getattr(v, 'image', '')), str(getattr(v, 'user', ''))]).lower()
                for k in keywords:
                    if k in text_fields:
                        score += 5
                # reward longer duration and higher resolution
                score += int(getattr(v, 'duration', 0))
                if vf:
                    score += int(getattr(vf, 'width', 0) / 1000)
            except Exception:
                pass

            if score > best_score:
                best_score = score
                best = (v, vf)

        # Fallback to first video if scoring failed
        if best is None:
            v = videos[0]
            vf = v.video_files[0] if hasattr(v, 'video_files') and v.video_files else None
        else:
            v, vf = best

        if vf is None:
            raise Exception('No downloadable video file found for selected Pexels entry')

        video_url = vf.link
        video_path = f"video_{index}.mp4"
        print(f"      -> Downloading from URL: {video_url}")
        with requests.get(video_url, stream=True) as r:
            r.raise_for_status()
            with open(video_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
        print(f"   ✅ Downloaded {video_path}")
        return video_path
    except Exception as e:
        print(f"   ⚠️ Pexels library call failed: {e}. Trying direct API fallback.")
        try:
            headers = {"Authorization": pexels_key}
            params = {"query": term, "per_page": 1, "orientation": "landscape"}
            api_url = "https://api.pexels.com/videos/search"
            print(f"      -> Sending request to Pexels direct API: {api_url} with params: {params}")
            response = requests.get("https://api.pexels.com/videos/search", headers=headers, params=params)
            response.raise_for_status()
            data = response.json()
            if not data.get("videos"):
                raise Exception("No videos found via direct API call.")
            
            video_url = data['videos'][0]['video_files'][0]['link']
            video_path = f"video_{index}.mp4"
            print(f"      -> Downloading from URL: {video_url}")
            with requests.get(video_url, stream=True) as r:
                r.raise_for_status()
                with open(video_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            print(f"   ✅ Downloaded {video_path} (direct API fallback).")
            return video_path
        except Exception as http_e:
            print(f"   ❌ All download attempts failed for '{term}': {http_e}")
            return None


def ask_llm_for_queries(segment_text, max_queries=2):
    """Ask the LLM to propose 1-2 short search queries for a segment.
    Returns a list of short query strings (best-effort)."""
    try:
        genai.configure(api_key=os.getenv("GEMINI_API_KEY"), transport='rest')
        model = genai.GenerativeModel('gemini-2.5-flash')
        prompt = (
            f"Propose up to {max_queries} short search phrases (1-4 words each) "
            "suitable for stock video lookup that match the following segment text. "
            "Return them as a comma-separated list only. Do not include any other text.\n\n"
            "Segment text:\n" + segment_text
        )
        resp = model.generate_content(prompt)
        if not resp or not getattr(resp, 'text', None):
            return []
        raw = resp.text.strip()
        parts = [p.strip() for p in re.split(r'[,\n]', raw) if p.strip()]
        return parts[:max_queries]
    except Exception:
        return []


def fetch_best_media_for_segment(preferred_search, segment_text, index, results_per_query=8):
    """Try multiple query variants (preferred explicit search, keyword-extracted, and LLM-suggested).
    Fetch candidates for each variant, score them, and return either a video path or an image path (video preferred).
    Returns a tuple: (media_path, media_type) where media_type is 'video' or 'image' or None on failure.
    """
    pexels_key = os.getenv("PEXELS_API_KEY")
    queries = []
    # 1) If the generator provided an explicit search token, use it first
    if preferred_search:
        queries.append(preferred_search)

    # 2) Keyword-extracted query
    keywords = extract_keywords(segment_text, top_n=4)
    if keywords:
        queries.append(' '.join(keywords))

    # 3) Ask the LLM for 1-2 short search phrases
    llm_qs = ask_llm_for_queries(segment_text, max_queries=2)
    for q in llm_qs:
        if q and q not in queries:
            queries.append(q)

    # Deduplicate while preserving order
    seen = set()
    queries = [q for q in queries if not (q in seen or seen.add(q))]

    if not queries:
        queries = [preferred_search or segment_text[:60]]

    print(f"   -> Query variants to try: {queries}")

    best_candidate = None
    best_score = -1

    headers = {"Authorization": pexels_key} if pexels_key else {}

    # Helper to score a candidate dict (video or image)
    def score_candidate(candidate, is_video=True, video_file=None):
        score = 0
        try:
            # textual match: check url, user, description/title
            text_fields = ' '.join([str(candidate.get('url', '')), str(candidate.get('image', '') or candidate.get('src', '')), str(candidate.get('user', '') or candidate.get('photographer', ''))]).lower()
            for k in re.findall(r"\w+", ' '.join(keywords)):
                if k in text_fields:
                    score += 8
            # prefer videos
            if is_video:
                score += 5
            # video resolution/width boost
            if is_video and video_file:
                score += int(video_file.get('width', 0) / 400)
            # duration boost for longer videos
            if is_video and candidate.get('duration'):
                score += int(candidate.get('duration', 0) / 2)
        except Exception:
            pass
        return score

    # Try each query variant and request multiple candidates
    for q in queries:
        try:
            # Prefer Pexels python client; if it misbehaves, use direct API
            api = API(pexels_key)
            try:
                api.search(q, page=1, results_per_page=results_per_query, type_='videos')
            except TypeError:
                api.search(q, page=1, results_per_page=results_per_query)
            entries = api.get_entries()
            # entries might be video objects or photo objects depending on query
            for v in entries:
                # Normalize candidate to dict-like
                cand = {}
                try:
                    cand['url'] = getattr(v, 'url', '')
                    cand['user'] = getattr(v, 'user', '')
                    cand['duration'] = getattr(v, 'duration', None)
                    # video files if present
                    vfiles = getattr(v, 'video_files', None)
                    if vfiles:
                        for vf in sorted(vfiles, key=lambda x: getattr(x, 'width', 0), reverse=True):
                            # score each video file
                            vf_dict = {'link': getattr(vf, 'link', None), 'width': getattr(vf, 'width', 0), 'height': getattr(vf, 'height', 0)}
                            s = score_candidate({'url': cand.get('url',''), 'user': cand.get('user',''), 'duration': cand.get('duration')}, is_video=True, video_file=vf_dict)
                            if s > best_score and vf_dict.get('link'):
                                best_score = s
                                best_candidate = ('video', vf_dict.get('link'))
                    else:
                        # treat as image candidate
                        # pexels photo objects may have src dict
                        src = getattr(v, 'src', None)
                        if src and isinstance(src, dict):
                            link = src.get('original') or src.get('large') or src.get('medium')
                            s = score_candidate({'url': cand.get('url',''), 'user': cand.get('user','')}, is_video=False)
                            if s > best_score and link:
                                best_score = s
                                best_candidate = ('image', link)
                except Exception:
                    continue
        except Exception:
            # try direct API for this query
            try:
                params = {'query': q, 'per_page': results_per_query, 'orientation': 'landscape'}
                resp = requests.get('https://api.pexels.com/videos/search', headers=headers, params=params)
                resp.raise_for_status()
                data = resp.json()
                for item in data.get('videos', []):
                    # each item is a dict with video_files
                    for vf in item.get('video_files', []):
                        link = vf.get('link')
                        s = score_candidate(item, is_video=True, video_file=vf)
                        if s > best_score and link:
                            best_score = s
                            best_candidate = ('video', link)
                # if no videos, try photo search
                if not best_candidate:
                    resp2 = requests.get('https://api.pexels.com/v1/search', headers=headers, params={'query': q, 'per_page': results_per_query})
                    resp2.raise_for_status()
                    photos = resp2.json().get('photos', [])
                    for p in photos:
                        src = p.get('src', {})
                        link = src.get('original') or src.get('large') or src.get('medium')
                        s = score_candidate(p, is_video=False)
                        if s > best_score and link:
                            best_score = s
                            best_candidate = ('image', link)
            except Exception:
                continue

    # If we found a best candidate, download it into a local path and return
    if best_candidate:
        typ, link = best_candidate
        if typ == 'video':
            out = f"video_{index}.mp4"
        else:
            out = f"image_{index}.jpg"
        try:
            print(f"      -> Downloading best candidate ({typ}) from: {link}")
            with requests.get(link, stream=True) as r:
                r.raise_for_status()
                with open(out, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            print(f"   ✅ Downloaded {out}")
            return out, typ
        except Exception as e:
            print(f"   ❌ Failed to download chosen candidate: {e}")

    # Final fallback: try the simpler single-video downloader
    vid = download_video_for_term(preferred_search or ' '.join(keywords), index)
    if vid:
        return vid, 'video'
    return None, None

def create_caption(text, start_time, duration, video_size):
    """Creates a TextClip for a segment of text."""
    # Ensure width is an integer and guard against TextClip failures
    try:
        width = int(video_size[0] * 0.8)
    except Exception:
        width = 1536

    try:
        txt = TextClip(
            text,
            fontsize=70,
            color='white',
            font='Arial-Bold',
            stroke_color='black',
            stroke_width=2,
            size=(width, None),  # 80% of video width
            method='caption'
        )
    except Exception:
        # Fallback: try without specifying a font or size (less strict)
        try:
            txt = TextClip(
                text,
                fontsize=70,
                color='white',
                stroke_color='black',
                stroke_width=2,
                method='caption'
            )
        except Exception:
            txt = None

    # If TextClip creation succeeded, verify it's not zero-size; otherwise fall back
    if txt is not None:
        try:
            w, h = getattr(txt, 'size', (0, 0))
            if (not w) or (not h):
                raise ValueError("zero-size text clip")
        except Exception:
            txt = None

    if txt is None:
        # Fallback: render with label method or use a simple ColorClip as last resort
        try:
            txt = TextClip(
                text,
                fontsize=60,
                color='white',
                stroke_color='black',
                stroke_width=2,
                method='label'
            )
        except Exception:
            txt = ColorClip(size=(width, 100), color=(0, 0, 0)).set_duration(duration)

    return txt.set_position(('center', 'bottom')).set_start(start_time).set_duration(duration)


def fit_to_1080p(clip, target_size=(1920, 1080), bg_color=(0, 0, 0)):
    """Scale a clip to fit within target_size and letterbox/pad to exactly target_size.
    Returns a CompositeVideoClip of size target_size with the original clip centered.
    """
    tw, th = target_size
    # Compute scale factor to fit within target while preserving aspect ratio
    scale_w = tw / clip.w if clip.w else 1
    scale_h = th / clip.h if clip.h else 1
    scale = min(scale_w, scale_h)

    # Avoid scaling to zero
    if scale <= 0:
        scale = 1

    new_w = max(1, int(clip.w * scale))
    new_h = max(1, int(clip.h * scale))
    scaled = clip.resize(newsize=(new_w, new_h))

    # Create background and composite centered
    bg = ColorClip(size=target_size, color=bg_color, duration=scaled.duration)
    comp = CompositeVideoClip([bg, scaled.set_position(('center', 'center'))], size=target_size)
    comp.fps = getattr(clip, 'fps', 24)
    return comp


STOPWORDS = set(["the","and","for","with","that","this","from","have","just","into","it's","its","a","an","of","in","on","to","is","are","you","we","be","as","by","at","or","which","will","your"]) 

def extract_keywords(text, top_n=4):
    words = [w.lower() for w in re.findall(r"\w+", text) if len(w) > 3]
    words = [w for w in words if w not in STOPWORDS]
    cnt = Counter(words)
    common = [w for w,_ in cnt.most_common(top_n)]
    return common

def split_text_into_phrases(text, max_words=6):
    words = text.split()
    phrases = []
    for i in range(0, len(words), max_words):
        phrases.append(' '.join(words[i:i+max_words]))
    return phrases

def create_title_card(title, duration=1.5, size=(1920,1080)):
    txt = TextClip(title, fontsize=90, color='white', stroke_color='black', stroke_width=3, method='label')
    bg = ColorClip(size=size, color=(0,0,0), duration=duration)
    card = CompositeVideoClip([bg, txt.set_position('center')], size=size).set_duration(duration)
    return card


def image_to_clip(image_path, duration, target_size=(1920,1080), ken_burns=True):
    """Convert a downloaded image into a video clip. Optionally apply a gentle Ken Burns zoom/pan.
    Returns a MoviePy clip sized to target_size.
    """
    try:
        from moviepy.editor import ImageClip
    except Exception:
        return None

    clip = ImageClip(image_path)
    # Scale while preserving aspect and then letterbox via fit_to_1080p's approach
    # We'll resize the image clip so its smaller side matches target smaller side to allow gentle zoom
    iw, ih = clip.w, clip.h
    tw, th = target_size
    scale = max(tw / iw if iw else 1, th / ih if ih else 1)
    # start slightly zoomed out if we want ken burns
    if ken_burns:
        start = clip.resize(newsize=(int(iw * scale * 0.98), int(ih * scale * 0.98))).set_duration(duration)
        end = clip.resize(newsize=(int(iw * scale * 1.04), int(ih * scale * 1.04))).set_duration(duration)
        # crossfade the resize by using fl_time transform
        def make_frame(t):
            frac = t / duration
            w = int(start.w + (end.w - start.w) * frac)
            h = int(start.h + (end.h - start.h) * frac)
            return clip.resize(newsize=(w, h)).get_frame(t)
        kb = clip.set_duration(duration).fl(make_frame)
        kb = fit_to_1080p(kb, target_size=target_size)
        kb = kb.set_fps(24)
        return kb
    else:
        # If image is smaller than target in either dimension, scale up the smaller side
        if iw < tw or ih < th:
            # scale so image fully covers target in at least one dimension, then fit_to_1080p will letterbox
            scale = max(tw / iw if iw else 1, th / ih if ih else 1)
            clip = clip.resize(newsize=(int(iw * scale), int(ih * scale)))
        else:
            # image already larger than target; just fit by width
            clip = clip.resize(width=tw)
        clip = fit_to_1080p(clip, target_size=target_size)
        clip = clip.set_duration(duration).set_fps(24)
        return clip

def main():
    """Main function to run the video creation pipeline."""
    topic = input("Enter the topic for your YouTube video: ")
    
    script = generate_script(topic)
    if not script:
        return

    # Parse script into segments (text and search term)
    script_segments = re.split(r'(\[search:.*?\])', script)
    segments = []
    for i in range(0, len(script_segments) - 1, 2):
        text = script_segments[i].strip()
        search_term = re.search(r'\[search:(.*?)\]', script_segments[i+1]).group(1).strip()
        if text and search_term: # Ensure both text and search term are present
            segments.append({"text": text, "search": search_term})

    if not segments:
        print("❌ Could not parse script into segments. Check script format.")
        return

    final_clips = []
    temp_files = []
    total_duration = 0

    # Add a title card
    print("\n🎬 Creating title card...")
    title_text = TextClip(topic.title(), fontsize=100, color='white', size=(1920, 1080)).set_duration(3)
    title_bg = ColorClip(size=(1920, 1080), color=(0,0,0), duration=3).set_fps(24) # Set FPS here
    title_card = CompositeVideoClip([title_bg, title_text.set_position('center')])
    final_clips.append(title_card)
    total_duration += 3

    # Process each segment
    for i, segment in enumerate(segments):
        try:
            print(f"\nProcessing segment {i+1}/{len(segments)}: '{segment['search']}'")
            
            # 1. Generate audio for the segment
            print("🎤 Generating audio...")
            audio_path = f"audio_{i}.mp3"
            tts = gTTS(text=segment['text'], lang='en', slow=False)
            tts.save(audio_path)
            print(f"   ✅ Audio for segment saved to {audio_path}")
            temp_files.append(audio_path)
            audio_clip = AudioFileClip(audio_path)
            segment_duration = audio_clip.duration

            # 2. Improve search term relevance by extracting keywords from the segment text
            keywords = extract_keywords(segment['text'], top_n=4)
            if keywords:
                refined_search = ' '.join(keywords)
            else:
                refined_search = segment['search']

            print(f"   -> Refined search term: '{refined_search}' (from keywords: {keywords})")

            # 2. Fetch best media for the segment (try multiple queries and types)
            media_path, media_type = fetch_best_media_for_segment(segment.get('search'), segment['text'], i)
            if not media_path:
                print(f"   ⚠️ Skipping segment due to media download failure.")
                continue
            temp_files.append(media_path)

            # 3. Prepare video or image clip
            if media_type == 'video':
                video_clip = VideoFileClip(media_path)
            else:
                # convert image to a still/ken-burns clip matching segment duration
                img_clip = image_to_clip(media_path, duration=segment_duration, target_size=(1920,1080), ken_burns=True)
                if img_clip is None:
                    print(f"   ⚠️ Could not create clip from image {media_path}. Skipping segment.")
                    continue
                video_clip = img_clip

            # Ensure video duration matches audio: loop or trim first, then fit to 1080p
            if video_clip.duration < segment_duration:
                video_clip = video_clip.fx(vfx.loop, duration=segment_duration)
            else:
                video_clip = video_clip.subclip(0, segment_duration)

            # Fit to 1920x1080 using letterboxing/padding to avoid zero-size crops
            video_clip = fit_to_1080p(video_clip, target_size=(1920, 1080))
            video_clip = video_clip.set_fps(24)
            # 4. Add a brief title card for the segment
            title_card = create_title_card(segment['search'].title(), duration=1.2)

            # 5. Create phrase-based captions (more readable)
            print("✍️ Generating captions...")
            captions = []
            phrases = split_text_into_phrases(segment['text'], max_words=6)
            # allocate durations proportionally across phrases
            phrase_durations = []
            total_words = sum(len(p.split()) for p in phrases) or 1
            for p in phrases:
                phrase_durations.append(segment_duration * (len(p.split()) / total_words))

            start = 0
            for p, pd in zip(phrases, phrase_durations):
                captions.append(create_caption(p, start, pd, (1920,1080)))
                start += pd
            print(f"   ✅ Generated {len(captions)} caption clips.")

            # 6. Combine into a composite clip (title card then main segment)
            segment_video = CompositeVideoClip([video_clip] + captions).set_audio(audio_clip)
            # Prepend title card as a short intro for the segment
            segment_full = concatenate_videoclips([title_card, segment_video], method='compose')
            final_clips.append(segment_full)
            total_duration += (1.2 + segment_duration)
            # done for segment

        except Exception as e:
            print(f"   ❌ Error processing segment {i+1}: {e}")

    if not final_clips:
        print("❌ No video clips were created. Aborting.")
        return

    # Concatenate all clips and write the final video
    print("\n🔧 Assembling final video... (this may take a few minutes)")
    final_video = concatenate_videoclips(final_clips, method="compose")
    final_video.write_videofile("final_video.mp4", codec="libx264", audio_codec="aac", temp_audiofile='temp-audio.m4a', remove_temp=True)
    print(f"✅🎉 Video assembled successfully: final_video.mp4")

    # Clean up temporary files
    print("🧹 Cleaning up temporary files...")
    for f in temp_files:
        if os.path.exists(f):
            os.remove(f)
    print("✅ Cleanup complete.")

if __name__ == "__main__":
    main()