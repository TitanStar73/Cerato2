"""
Manages the main timeline
"""
from .source import *
from .effects import *

import numpy as np
import numpy as np
from moviepy import AudioFileClip, CompositeAudioClip, VideoClip, ColorClip, CompositeVideoClip, VideoFileClip
from functools import lru_cache
import cv2

def _cover(frame, W, H):
    h, w = frame.shape[:2]
    scale = max(W / w, H / h)

    # crop the source to the target proportions
    cw, ch = min(w, max(1, round(W / scale))), min(h, max(1, round(H / scale)))
    x, y = (w - cw) // 2, (h - ch) // 2
    frame = frame[y:y + ch, x:x + cw]

    # then resize
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return cv2.resize(frame, (W, H), interpolation=interp)


class AudioTimeline:
    def __init__(self, audio: AudioFile | AudioLink, start = 0, end = 0):
        """
        Holds an audio file in the timeline
        """
        self.audio = audio
        self.start = start
        self.end = end
        self.bindings = []
        self.clip = None

    def _build(self, preview=True):
        self.audio._download(not preview)
        self.clip = AudioFileClip(self.audio.filepath)
        for binding in self.bindings:
            binding._build(preview, self)
        self.clip = self.clip.subclipped(0, min(self.end - self.start, self.clip.duration)).with_start(self.start)

    def bind(self, binding):
        self.bindings.append(binding)

    def __add__(self, other):
        self.bindings.append(other)
        return self


class VideoTimeline:
    def __init__(self, video: VideoLink | VideoFile, start = 0, end = 0, z = 0):
        """
        Holds a video file in the timeline
        - start: Time in the timeline when it should start
        - end: Time in the timeline when it should end
        - z: z-value (higher = in front)
        """
        self.video = video
        self.start = start
        self.end = end
        self.z = z
        self.bindings = []
        self.clip = None


    def _build(self, preview=True):
        self.video._download(not preview)
        self.clip = VideoFileClip(self.video.filepath,audio = False)
        for binding in self.bindings:
            binding._build(preview, self)

    
    def _get_frame(self, t, res):
        W,H = res
        rgb = self.clip.get_frame(t)
        hh,ww = rgb.shape[:2]
        frame = np.empty((hh,ww,4), dtype=np.uint8)
        frame[:,:,:3] = rgb
        frame[:,:,3] = 255

        for binding in self.bindings:
            frame = binding._get_frame(t, res, frame, self)

        return _cover(frame,W,H)

    def bind(self, binding):
        self.bindings.append(binding)

    def __add__(self, other):
        self.bindings.append(other)
        return self


class Timeline:
    def __init__(self, resolution = (1080,1080), preview_resolution = (480,480), fps = 60, preview_fps = 30):
        self.video_timeline = []
        self.audio_timeline = []
        self.resolution = resolution
        self.preview_resolution = preview_resolution
        self.fps = fps
        self.preview_fps = preview_fps
        self.filepath = None

        self.start = 0
        self.end = 0
        self.duration = 0
    
    def append_video(self, item):
        self.video_timeline.append(item)
        self.end = max(self.end, self.video_timeline[-1].end)
    
    def append_audio(self, item):
        self.audio_timeline.append(item)
        self.end = max(self.end, self.audio_timeline[-1].end)

    def render(self, filepath, preview=True):
        W, H = self.preview_resolution if preview else self.resolution
        FPS = self.preview_fps if preview else self.fps
        DURATION = self.end - self.start

        for x in self.audio_timeline:
            x._build(preview)
        
        audio = CompositeAudioClip([x.clip for x in self.audio_timeline]) if self.audio_timeline else None


        for x in self.video_timeline:
            x._build(preview)

        def create_clip(vt):
            duration = min(vt.end - vt.start, vt.clip.duration) #the clip may be shorter than its slot, e.g. after VideoTrim

            @lru_cache(maxsize=1)
            def make_frame(t):
                return vt._get_frame(t, (W,H))

            rgb = VideoClip(lambda t: make_frame(t)[:,:,:3], duration=duration)
            mask = VideoClip(lambda t: make_frame(t)[:,:,3]/255, is_mask=True, duration=duration)
            return rgb.with_mask(mask).with_start(vt.start)

        layers = [create_clip(vt) for vt in sorted(self.video_timeline, key=lambda x:x.z)]

        bg = ColorClip((W,H), duration=DURATION)
        video = CompositeVideoClip([bg]+layers).with_audio(audio)
        video.write_videofile(filepath, fps=FPS, codec="libx264", audio_codec="aac")



if __name__ == "__main__":
    tl = Timeline()
    
    a1 = AudioTimeline(AudioFile("song.wav"), start=2, end=5)
    a1.bind(AudioVolume(5))
    tl.append_audio(
        a1
    )

    v1 = VideoTimeline(VideoFile("P1.mp4"), start=1,end=4)
    v1.bind(VideoRotate(180))
    tl.append_video(v1)
    
    tl.render("output.mp4")