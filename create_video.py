import google.generativeai as genai
from dotenv import load_dotenv
import os
try:
    # Pillow >=10 renamed ANTIALIAS -> Resampling.LANCZOS; ensure older code using
    # PIL.Image.ANTIALIAS still works.
    from PIL import Image
    if not hasattr(Image, 'ANTIALIAS') and hasattr(Image, 'Resampling'):
        Image.ANTIALIAS = Image.Resampling.LANCZOS
except Exception:
    # If PIL is not installed yet or import fails, let other parts handle it.
    pass
from gtts import gTTS
from moviepy.editor import VideoFileClip, AudioFileClip, concatenate_videoclips
from moviepy.video.fx import all as vfx
from pexels_api import API
import math
import re
import requests

# Load environment variables
load_dotenv()

def generate_script(topic):
    """Generates a video script using Gemini."""
    print("🤖 Generating script...")
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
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
        if model is None:
            # If we couldn't construct the model object, try to list available models
            raise RuntimeError("Requested model not instantiated")

        response = model.generate_content(prompt)
        print("✅ Script generated successfully.")
        return response.text
    except Exception as e:
        print(f"❌ Error generating script: {e}")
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

        print("\nTip: update the model name passed to genai.GenerativeModel(...) to one of the supported models above or contact your account admin if a model should be available.")
        return None

def create_audio(text, filename="speech.mp3"):
    """Creates an audio file from text."""
    print("🎤 Generating audio...")
    try:
        # Clean up the text for TTS by removing search term lines
        clean_text = re.sub(r'\[search:.*?\]', '', text).strip()
        tts = gTTS(text=clean_text, lang='en', slow=False)
        tts.save(filename)
        print(f"✅ Audio saved to {filename}")
        return filename
    except Exception as e:
        print(f"❌ Error creating audio: {e}")
        return None

def get_video_clips(script_text):
    """Downloads video clips from Pexels based on search terms in the script."""
    print("🎬 Searching for video clips...")
    pexels_api = API(os.getenv("PEXELS_API_KEY"))
    search_terms = re.findall(r'\[search:(.*?)\]', script_text)
    video_paths = []

    if not search_terms:
        print("⚠️ No search terms found in the script. Using the main topic.")
        search_terms = [re.sub(r'\[.*?\]', '', script_text).strip().split()[0]]

    for i, term in enumerate(search_terms):
        term = term.strip()
        print(f"   -> Searching for '{term}'...")
        try:
            # Some versions of pexels_api accept a `type_` kwarg, others don't.
            # Try with type_ first, then fall back to calling without it.
            try:
                pexels_api.search(term, page=1, results_per_page=1, type_='videos')
            except TypeError:
                # older/newer versions might raise TypeError for unexpected kwarg
                pexels_api.search(term, page=1, results_per_page=1)
            videos = pexels_api.get_entries()
            if videos:
                # Find a suitable video file (usually the largest resolution)
                video_url = None
                for video_file in videos[0].video_files:
                    if 'hd' in video_file.quality or 'uhd' in video_file.quality:
                         if video_file.width >= 1920 and video_file.link:
                            video_url = video_file.download
                            break
                
                if not video_url: # fallback to any
                    video_url = videos[0].video_files[0].download

                # Download the video
                video_path = f"video_{i}.mp4"
                with requests.get(video_url, stream=True) as r:
                    r.raise_for_status()
                    with open(video_path, 'wb') as f:
                        for chunk in r.iter_content(chunk_size=8192):
                            f.write(chunk)
                video_paths.append(video_path)
                print(f"   ✅ Downloaded {video_path}")
            else:
                print(f"   ❌ No video found for '{term}'.")
        except Exception as e:
            # If the pexels_api library fails for any reason, fall back to the
            # official Pexels HTTP API endpoint so the script can still try to
            # fetch a video.
            print(f"   ⚠️ Library call failed for '{term}': {e}. Trying HTTP fallback...")
            try:
                pexels_key = os.getenv("PEXELS_API_KEY")
                if not pexels_key:
                    raise RuntimeError("No PEXELS_API_KEY provided for HTTP fallback")
                headers = {"Authorization": pexels_key}
                params = {"query": term, "per_page": 1}
                resp = requests.get("https://api.pexels.com/videos/search", headers=headers, params=params, timeout=15)
                resp.raise_for_status()
                data = resp.json()
                if data.get("videos"):
                    video_file = data["videos"][0]["video_files"][0]
                    video_url = video_file.get("link") or video_file.get("download")
                    if video_url:
                        video_path = f"video_{i}.mp4"
                        with requests.get(video_url, stream=True) as r:
                            r.raise_for_status()
                            with open(video_path, 'wb') as f:
                                for chunk in r.iter_content(chunk_size=8192):
                                    f.write(chunk)
                        video_paths.append(video_path)
                        print(f"   ✅ Downloaded {video_path} (HTTP fallback)")
                        continue
                print(f"   ❌ No video found for '{term}' via HTTP fallback.")
            except Exception as http_e:
                print(f"   ❌ Error fetching video for '{term}' (HTTP fallback): {http_e}")

    return video_paths

def assemble_video(video_paths, audio_path, output_filename="final_video.mp4"):
    """Assembles the video from clips and audio."""
    print("🔧 Assembling video...")
    if not video_paths or not audio_path:
        print("❌ Cannot assemble video. Missing video clips or audio.")
        return

    try:
        audio_clip = AudioFileClip(audio_path)
        total_duration = audio_clip.duration
        
        # Calculate duration for each video clip
        num_clips = len(video_paths)
        duration_per_clip = math.ceil(total_duration / num_clips)

        final_clips = []
        for path in video_paths:
            clip = VideoFileClip(path)
            # Resize to 1080p, maintaining aspect ratio
            clip = clip.resize(height=1080)
            # Crop to 1920x1080
            clip = clip.crop(x_center=clip.w/2, y_center=clip.h/2, width=1920, height=1080)

            # Trim or loop the clip to fit the desired duration
            if clip.duration > duration_per_clip:
                clip = clip.subclip(0, duration_per_clip)
            else:
                clip = clip.fx(vfx.loop, duration=duration_per_clip) # type: ignore
            
            final_clips.append(clip)

        final_video = concatenate_videoclips(final_clips, method="compose")
        final_video = final_video.set_audio(audio_clip)
        final_video.write_videofile(output_filename, codec="libx264", audio_codec="aac")
        
        print(f"🎉 Video assembled successfully: {output_filename}")

    except Exception as e:
        print(f"❌ Error assembling video: {e}")
    finally:
        # Clean up downloaded files
        print("🧹 Cleaning up temporary files...")
        for path in video_paths:
            if os.path.exists(path):
                os.remove(path)
        if os.path.exists(audio_path):
            os.remove(audio_path)
        print("✅ Cleanup complete.")


def main():
    """Main function to run the video creation pipeline."""
    topic = input("Enter the topic for your YouTube video: ")
    
    script = generate_script(topic)
    if not script:
        return

    audio_file = create_audio(script)
    if not audio_file:
        return

    video_files = get_video_clips(script)
    if not video_files:
        print("❌ No video clips were downloaded. Aborting video creation.")
        if os.path.exists(audio_file):
            os.remove(audio_file)
        return

    assemble_video(video_files, audio_file)

if __name__ == "__main__":
    main()