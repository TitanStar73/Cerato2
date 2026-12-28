"""
Add effects!

- Bindings are applied in the order they are added
- Where a value can be a function, it is called with t (seconds since the clip started), e.g. VideoZoom(lambda t: 1 + 0.1*t)
- Sizes and distances are fractions, not pixels, as the preview and the final render have different resolutions
- Functions should only depend on t. Renders reuse earlier chunks where the values are the same, see _hash
"""

import subprocess

import cv2
import numpy as np
from moviepy import AudioArrayClip
from moviepy.config import FFMPEG_BINARY
from moviepy.tools import convert_to_seconds

def _value(value, t):
    """Values can be a constant, or a function of t"""
    return value(t) if callable(value) else value

def _values(value, ts):
    """The value at each of ts, for _hash. Compares what a function returns, as the functions themselves can't be compared"""
    return [None if v is None else float(v) for v in (_value(value, t) for t in ts)]

def _hash_binding(binding, *args):
    """binding._hash(*args) along with the type of the binding, or None if the binding has no hash"""
    cls = type(binding)
    if "_hash" not in vars(cls): #an inherited one doesn't know about what the subclass changed
        return None
    value = binding._hash(*args)
    return None if value is None else [cls.__module__, cls.__qualname__, value]

def _fade_level(t, duration, fade_in, fade_out):
    """0 -> 1 over the first fade_in seconds, 1 -> 0 over the last fade_out seconds. t can be a Numpy Array"""
    level = np.ones_like(t, dtype=float)
    if fade_in:
        level = np.minimum(level, t / fade_in)
    if fade_out:
        level = np.minimum(level, (duration - t) / fade_out)
    return np.maximum(level, 0)

def _scale_audio(clip, get_level):
    """Multiplies the audio by get_level(t), where t is a Numpy Array"""
    def scale(get_frame, t):
        sound = get_frame(t)
        level = get_level(np.clip(np.atleast_1d(t), 0, clip.duration)) #moviepy also asks for times outside of the clip
        return sound * (level[:, None] if np.ndim(sound) == 2 else level)

    return clip.transform(scale)

def _scale_alpha(frame, level):
    """Multiplies the opacity of the frame by level"""
    frame = frame.copy()
    frame[:, :, 3] = np.round(frame[:, :, 3] * np.clip(level, 0, 1))
    return frame

def _warp(frame, matrix, size):
    """
    Moves every point (x, y) of the frame to matrix @ (x, y, 1), on a new frame of the given size (w, h)
    Anything left uncovered is transparent
    """
    matrix = np.array(matrix, dtype=float)
    matrix[:, 2] += matrix[:, :2] @ (0.5, 0.5) - 0.5 #cv2 measures from the center of the first pixel, not its corner

    # the color is extended past the edges, so that they don't blend into black
    rgb = cv2.warpAffine(np.ascontiguousarray(frame[:, :, :3]), matrix, size, borderMode=cv2.BORDER_REPLICATE)
    alpha = cv2.warpAffine(np.ascontiguousarray(frame[:, :, 3]), matrix, size, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return np.dstack([rgb, alpha])

class AudioBinding:
    def __init__(self):
        pass

    def _build(self, preview, at):
        """Run once, edit at.clip -> Moviepy Audio Clip object""" 
        pass

    def _hash(self, at, duration):
        """
        Everything that decides what this binding does. If it is the same as in an earlier render, the audio from then is reused
        at: parent AudioTimeline object, already built
        duration: of at.clip just before this binding was built

        Return any mix of numbers, strings, lists, dicts and Numpy Arrays, or None to always render again
        Every binding needs its own, it is not inherited
        """
        return None

class VideoBinding:
    def __init__(self):
        pass

    def _build(self, preview, vt):
        """Run once, edit vt.clip -> Moviepy Video Clip object""" 
        pass

    def _get_frame(self, t, res, frame, vt):
        """
        t: seconds since start
        res: final output resolution -> not the same as frame's dimensions
        frame: Numpy Array
        vt: parent VideoTimeline object

        
        It is suggested that you work with frame's dimensions for most tasks, and let cropping and centering happen automatically. 
        """
        return frame

    def _hash(self, ts, vt, duration):
        """
        Everything that decides what this binding does to the frames at ts. If it is the same as in an earlier render, the frames from then are reused
        ts: list of t, one for each frame of the chunk
        vt: parent VideoTimeline object, already built
        duration: of vt.clip just before this binding was built

        Return any mix of numbers, strings, lists, dicts and Numpy Arrays, or None to always render again
        Every binding needs its own, it is not inherited. After changing the code of your own binding, change its hash too (e.g. add a version number)
        """
        return None


class AudioVolume(AudioBinding):
    def __init__(self, volume=1):
        """Change the volume of the audio, multiplying it by volume. Can be a function of t"""
        super().__init__()
        self.volume = volume

    def _build(self, preview, at):
        if callable(self.volume):
            at.clip = _scale_audio(at.clip, lambda ts: np.array([self.volume(t) for t in ts]))
        else:
            at.clip = at.clip.with_volume_scaled(self.volume)

    def _hash(self, at, duration):
        if not callable(self.volume):
            return self.volume
        # ~1000 times per second. They are random (but always the same), as evenly spaced times can miss a repeating pattern
        return _values(self.volume, np.random.default_rng(0).uniform(0, duration, int(duration * 1000) + 1))

class AudioTrim(AudioBinding):
    def __init__(self, start = 0, end = None):
        """Trim the clip from start to end. End may be -ve to indicate distance from the end of the clip"""
        super().__init__()
        self.start = start
        self.end = end

    def _build(self, preview, at):
        at.clip = at.clip.subclipped(self.start, self.end)

    def _hash(self, at, duration):
        return [self.start, self.end]

class AudioSpeed(AudioBinding):
    def __init__(self, speed=1, keep_pitch=True):
        """
        Multiply the speed of the audio by speed. -ve plays it in reverse
        - keep_pitch: False makes the pitch follow the speed, like a tape (faster = higher)
        """
        super().__init__()
        if speed == 0:
            raise ValueError("Audio can't have a speed of 0")
        self.speed = speed
        self.keep_pitch = keep_pitch

    def _build(self, preview, at):
        fps, speed = at.clip.fps, abs(self.speed)
        sound = at.clip.to_soundarray(fps=fps).reshape(-1, at.clip.nchannels)
        if self.speed < 0:
            sound = sound[::-1]

        if speed != 1:
            if self.keep_pitch:
                # atempo is only smooth from 0.5 to 2, so split it into equal steps
                steps = int(np.ceil(abs(np.log2(speed))))
                filters = ",".join([f"atempo={speed ** (1 / steps):.9f}"] * steps)
            else:
                filters = f"asetrate={round(fps * speed)},aresample={fps}"

            # atempo loses a bit of the end, so add silence for it to lose, then cut to the exact length
            filters = "apad=pad_dur=1," + filters
            length = round(len(sound) / speed)

            raw = ["-f", "f32le", "-ar", str(fps), "-ac", str(at.clip.nchannels)]
            out = subprocess.run(
                [FFMPEG_BINARY, "-v", "error", *raw, "-i", "pipe:0", "-af", filters, *raw, "pipe:1"],
                input=sound.astype("<f4").tobytes(), stdout=subprocess.PIPE, check=True,
            ).stdout
            sound = np.frombuffer(out, dtype="<f4").reshape(-1, at.clip.nchannels)[:length]

        at.clip = AudioArrayClip(sound, fps=fps)

    def _hash(self, at, duration):
        return [self.speed, self.keep_pitch]

class AudioFade(AudioBinding):
    def __init__(self, fade_in = 0, fade_out = 0):
        """Fade the volume in and out, over the given seconds. Add it after AudioTrim and AudioSpeed, as they change where the clip ends"""
        super().__init__()
        self.fade_in = fade_in
        self.fade_out = fade_out

    def _build(self, preview, at):
        duration = min(at.end - at.start, at.clip.duration)
        at.clip = _scale_audio(at.clip, lambda t: _fade_level(t, duration, self.fade_in, self.fade_out))

    def _hash(self, at, duration):
        return [self.fade_in, self.fade_out]

class VideoTrim(VideoBinding):
    def __init__(self, start = 0, end = None):
        """Trim the clip from start to end. End may be -ve to indicate distance from the end of the clip"""
        super().__init__()
        self.start = start
        self.end = end

    def _build(self, preview, vt):
        vt.clip = vt.clip.subclipped(self.start, self.end)

    def _hash(self, ts, vt, duration):
        # end is left out as it doesn't change the frames before it, so making a clip longer only renders the new part
        start = convert_to_seconds(self.start)
        return round(float(start + duration if start < 0 else start), 9)

class VideoSpeed(VideoBinding):
    def __init__(self, speed=1):
        """Multiply the speed of the video by speed. -ve plays it in reverse, 0 freezes the first frame"""
        super().__init__()
        self.speed = speed

    def _build(self, preview, vt):
        clip, speed = vt.clip, abs(self.speed)
        if speed == 0:
            vt.clip = clip.time_transform(lambda t: 0).with_duration(vt.end - vt.start)
        elif self.speed > 0:
            vt.clip = clip.time_transform(lambda t: t * speed).with_duration(clip.duration / speed)
        else:
            vt.clip = clip.transform(self._reversed(clip, speed)).with_duration(clip.duration / speed)

    def _reversed(self, clip, speed):
        # Going back a frame restarts ffmpeg, which is slow. So read chunks of frames forwards, then play them backwards
        last = max(0, int(np.ceil(clip.duration * clip.fps - 1e-5)) - 1)
        frames = {}

        def get_reversed(get_frame, t):
            i = max(0, last - int(t * speed * clip.fps + 1e-5))
            if i not in frames:
                frames.clear()
                chunk = max(1, min(60, 256 * 1024**2 // (clip.w * clip.h * 3))) #at most 256MB
                for j in range(max(0, i - chunk + 1), i + 1):
                    frames[j] = get_frame(j / clip.fps)
            return frames[i]

        return get_reversed

    def _hash(self, ts, vt, duration):
        return [float(self.speed), round(duration, 9) if self.speed < 0 else None] #reverse counts back from the end

class VideoCrop(VideoBinding):
    def __init__(self, x1 = 0, y1 = 0, x2 = None, y2 = None, fill = False):
        """
        Keep only the region from (x1, y1) to (x2, y2), the rest becomes transparent (so black, if nothing is behind)
        Fractions of the frame, (0, 0) is the top left and (1, 1) the bottom right. May be -ve to indicate distance from the right/bottom
        Each can be a function of t
        - fill: Enlarge the region to fill the screen, instead of leaving it where it was. It is then centered, so VideoZoom and VideoPosition can place it anywhere
        """
        super().__init__()
        self.x1 = x1
        self.y1 = y1
        self.x2 = x2
        self.y2 = y2
        self.fill = fill

    def _get_frame(self, t, res, frame, vt):
        def edges(start, end):
            start, end = _value(start, t), _value(end, t)
            end = 1 if end is None else end
            return [min(1, max(0, v + 1 if v < 0 else v)) for v in (start, end)]

        h, w = frame.shape[:2]
        x1, x2 = edges(self.x1, self.x2)
        y1, y2 = edges(self.y1, self.y2)

        if not self.fill:
            # how much of each pixel is inside the region, so that moving edges are smooth
            inside_x = np.clip(np.minimum(np.arange(w) + 1, x2 * w) - np.maximum(np.arange(w), x1 * w), 0, 1)
            inside_y = np.clip(np.minimum(np.arange(h) + 1, y2 * h) - np.maximum(np.arange(h), y1 * h), 0, 1)
            return _scale_alpha(frame, np.outer(inside_y, inside_x))

        if x1 >= x2 or y1 >= y2:
            raise ValueError(f"VideoCrop leaves nothing to fill the screen with at t={t}: ({x1}, {y1}) to ({x2}, {y2})")
        left, top = min(round(x1 * w), w - 1), min(round(y1 * h), h - 1)
        return frame[top:max(round(y2 * h), top + 1), left:max(round(x2 * w), left + 1)]

    def _hash(self, ts, vt, duration):
        return [_values(v, ts) for v in (self.x1, self.y1, self.x2, self.y2)]

class VideoZoom(VideoBinding):
    def __init__(self, x = 1, y = None):
        """
        Zoom in (>1) or out (<1) from the center. -ve mirrors, e.g. VideoZoom(-1, 1) flips left and right
        - y: Same as x if None
        Each can be a function of t
        To zoom into another point, bring it to the center first with VideoPosition
        """
        super().__init__()
        self.x = x
        self.y = y

    def _get_frame(self, t, res, frame, vt):
        x = _value(self.x, t)
        y = x if self.y is None else _value(self.y, t)
        if x == 0 or y == 0:
            return np.zeros_like(frame)

        # shrink with INTER_AREA as _warp would skip pixels, then _warp makes up for the rounding
        h, w = frame.shape[:2]
        sw, sh = max(1, round(w * min(1, abs(x)))), max(1, round(h * min(1, abs(y))))
        if (sw, sh) != (w, h):
            frame = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)

        return _warp(frame, [[x * w / sw, 0, w / 2 * (1 - x)], [0, y * h / sh, h / 2 * (1 - y)]], (w, h))

    def _hash(self, ts, vt, duration):
        return [_values(self.x, ts), _values(self.y, ts)]

class VideoPosition(VideoBinding):
    def __init__(self, x = 0, y = 0):
        """
        Move the video from the center, +ve x is right and +ve y is down
        Fractions of the final output, e.g. VideoPosition(0.5, 0) puts the video's center on the right edge
        Each can be a function of t
        For picture in picture, add it after VideoZoom
        """
        super().__init__()
        self.x = x
        self.y = y

    def _get_frame(self, t, res, frame, vt):
        W, H = res
        h, w = frame.shape[:2]
        scale = max(W / w, H / h) #how much the frame gets resized by at the end, to cover the output
        return _warp(frame, [[1, 0, _value(self.x, t) * W / scale], [0, 1, _value(self.y, t) * H / scale]], (w, h))

    def _hash(self, ts, vt, duration):
        return [_values(self.x, ts), _values(self.y, ts)]

class VideoRotate(VideoBinding):
    def __init__(self, degrees = 0, expand = True):
        """
        Rotate the video clockwise, -ve is anticlockwise
        - degrees: Can be a function of t
        - expand: Grow the frame to fit the rotated video, instead of cutting its corners off. Use False when spinning, or the size will change with the angle
        """
        super().__init__()
        self.degrees = degrees
        self.expand = expand

    def _get_frame(self, t, res, frame, vt):
        angle = np.radians(_value(self.degrees, t))
        c, s = np.cos(angle), np.sin(angle)
        h, w = frame.shape[:2]
        W, H = (round(w * abs(c) + h * abs(s)), round(w * abs(s) + h * abs(c))) if self.expand else (w, h)
        return _warp(frame, [[c, -s, (W - c * w + s * h) / 2], [s, c, (H - s * w - c * h) / 2]], (W, H))

    def _hash(self, ts, vt, duration):
        return [_values(self.degrees, ts), bool(self.expand)]

class VideoOpacity(VideoBinding):
    def __init__(self, opacity = 1):
        """Change the opacity, from 0 (invisible) to 1 (unchanged). Can be a function of t"""
        super().__init__()
        self.opacity = opacity

    def _get_frame(self, t, res, frame, vt):
        return _scale_alpha(frame, _value(self.opacity, t))

    def _hash(self, ts, vt, duration):
        return _values(self.opacity, ts)

class VideoFade(VideoBinding):
    def __init__(self, fade_in = 0, fade_out = 0):
        """Fade in from, and out to, whatever is behind the video, over the given seconds"""
        super().__init__()
        self.fade_in = fade_in
        self.fade_out = fade_out

    def _level(self, t, vt):
        duration = min(vt.end - vt.start, vt.clip.duration)
        # end - start is slightly off depending on where the clip is, so round it to look the same everywhere
        return np.round(_fade_level(t, duration, self.fade_in, self.fade_out), 9)

    def _get_frame(self, t, res, frame, vt):
        return _scale_alpha(frame, self._level(t, vt))

    def _hash(self, ts, vt, duration):
        return self._level(np.array(ts), vt)

class VideoColor(VideoBinding):
    def __init__(self, brightness = 1, contrast = 1, saturation = 1):
        """
        Change the colors, 1 leaves each unchanged
        - brightness: 0 is black
        - contrast: 0 is flat grey
        - saturation: 0 is black and white
        Each can be a function of t
        """
        super().__init__()
        self.brightness = brightness
        self.contrast = contrast
        self.saturation = saturation

    def _get_frame(self, t, res, frame, vt):
        brightness, contrast, saturation = _value(self.brightness, t), _value(self.contrast, t), _value(self.saturation, t)
        grey = np.tile([0.299, 0.587, 0.114], (3, 1))
        matrix = brightness * contrast * (saturation * np.eye(3) + (1 - saturation) * grey)
        offset = np.full((3, 1), 128 * (1 - contrast)) #contrast is around the middle, 128
        rgb = cv2.transform(np.ascontiguousarray(frame[:, :, :3]), np.hstack([matrix, offset]))
        return np.dstack([rgb, frame[:, :, 3]])

    def _hash(self, ts, vt, duration):
        return [_values(v, ts) for v in (self.brightness, self.contrast, self.saturation)]

class VideoBlur(VideoBinding):
    def __init__(self, amount = 0.01):
        """Blur the video. amount is a fraction of the frame's smaller side, 0 is unchanged. Can be a function of t"""
        super().__init__()
        self.amount = amount

    def _get_frame(self, t, res, frame, vt):
        sigma = _value(self.amount, t) * min(frame.shape[:2])
        return cv2.GaussianBlur(frame, (0, 0), sigma) if sigma > 0 else frame

    def _hash(self, ts, vt, duration):
        return _values(self.amount, ts)
