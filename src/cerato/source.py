"""
Get videos, songs, etc.
"""

import yt_dlp

def download_videos(links:list, high_res = False):
    """
    Downloads all videos in links:list
    links: list of youtube links
    high_res: Keep false by default. Uses significantly more space.
    """
    #strips everything down to ids
    idds = [x.split("&")[0][-11:] for x in links]

    format_str = "(bv*)+(ba[ext=m4a]/ba[ext=webm]/ba)/b" if high_res else "bv*[height<=480]+ba/b[height<=480] / wv*+ba/w"

    for i, idd in enumerate(idds):
        url = f"https://www.youtube.com/watch?v={idd}"
        
        ydl_opts = {
            #"format": "bestvideo*+bestaudio/best",
            "format": format_str,
            "merge_output_format": "mp4",
            "outtmpl": f"output_{idd}.mp4",
            "js_runtimes": {
                "node": {}
            },
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
