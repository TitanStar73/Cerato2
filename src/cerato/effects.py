"""
Add effects!
"""

class AudioBinding:
    def __init__(self):
        pass

    def _build(self, preview, at):
        """Run once, edit at.clip -> Moviepy Audio Clip object""" 
        pass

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


class AudioVolume(AudioBinding):
    def __init__(self, volume=1):
        """Change the volume of the audio, multiplying it by volume"""
        super().__init__()
        self.volume = volume

    def _build(self, preview, at):
        at.clip = at.clip.with_volume_scaled(self.volume)

class AudioTrim(AudioBinding):
    def __init__(self, start = 0, end = None):
        """Trim the clip from start to end. End may be -ve to indicate distance from the end of the clip"""
        super().__init__()
        self.start = start
        self.end = end

    def _build(self, preview, at):
        at.clip = at.clip.subclipped(self.start, self.end)

class VideoTrim(VideoBinding):
    def __init__(self, start = 0, end = None):
        """Trim the clip from start to end. End may be -ve to indicate distance from the end of the clip"""
        super().__init__()
        self.start = start
        self.end = end

    def _build(self, preview, vt):
        vt.clip = vt.clip.subclipped(self.start, self.end)

class VideoReverse(VideoBinding):
    def __init__(self):
        """Flips frame 180 deg"""
        super().__init__()

    def _get_frame(self, t, res, frame, vt):
        return frame[::-1, ::-1]