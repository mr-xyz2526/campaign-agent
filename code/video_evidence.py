"""Build cached, timestamped frame evidence for the local video creatives.

This module only extracts observable video structure. It does not score ads or
make campaign recommendations; those decisions remain in campaign_agent.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from typing import Any


CACHE_VERSION = "opencv-pyscenedetect-v1"
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _select_samples(
    scenes: list[tuple[float, float]], duration: float, fps: float, max_frames: int
) -> list[tuple[float, int | None]]:
    """Return representative seconds and scene indices, including both ends."""
    last_time = max(0.0, duration - (1.0 / fps if fps > 0 else 0.04))
    candidates: list[tuple[float, int | None]] = [(0.0, 0)]
    if scenes:
        candidates.extend(((start + end) / 2.0, index) for index, (start, end) in enumerate(scenes))
    else:
        # When there are no detected cuts, use a bounded sweep for temporal coverage.
        sample_count = min(max_frames, max(1, math.ceil(duration * 2.0)))
        candidates.extend(
            (last_time * index / max(1, sample_count - 1), None)
            for index in range(sample_count)
        )
    candidates.append((last_time, len(scenes) - 1 if scenes else None))

    by_frame: dict[int, tuple[float, int | None]] = {}
    for timestamp, scene_index in sorted(candidates, key=lambda item: item[0]):
        bounded_time = max(0.0, min(last_time, timestamp))
        frame_index = round(bounded_time * fps) if fps > 0 else 0
        by_frame.setdefault(frame_index, (bounded_time, scene_index))
    samples = [by_frame[index] for index in sorted(by_frame)]

    if len(samples) > max_frames:
        if max_frames == 1:
            return [samples[0]]
        selected_indices = [round(i * (len(samples) - 1) / (max_frames - 1)) for i in range(max_frames)]
        samples = [samples[index] for index in selected_indices]
    return samples


def extract_video_evidence(
    video_path: Path,
    cache_root: Path,
    *,
    max_frames: int = 40,
    max_width: int = 768,
) -> dict[str, Any]:
    """Extract scene-centre frames into a content-addressed local cache."""
    video_path = video_path.resolve()
    if not video_path.is_file():
        raise FileNotFoundError(video_path)
    if max_frames < 1 or max_width < 1:
        raise ValueError("max_frames and max_width must be positive")

    try:
        import cv2
        from scenedetect import SceneManager, open_video
        from scenedetect.detectors import AdaptiveDetector
    except ImportError as exc:
        raise RuntimeError(
            "Video evidence dependencies are missing. Install code/requirements-media.txt."
        ) from exc

    content_sha256 = sha256_file(video_path)
    settings = f"{CACHE_VERSION}:{max_frames}:{max_width}"
    cache_key = hashlib.sha256(f"{content_sha256}:{settings}".encode("utf-8")).hexdigest()
    asset_dir = cache_root / cache_key
    metadata_path = asset_dir / "evidence.json"
    if metadata_path.is_file():
        try:
            cached = json.loads(metadata_path.read_text(encoding="utf-8"))
            if all(Path(frame["file_path"]).is_file() for frame in cached.get("frames", [])):
                return cached
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            pass

    video = open_video(str(video_path))
    scene_manager = SceneManager()
    scene_manager.add_detector(AdaptiveDetector())
    scene_manager.detect_scenes(video=video)
    scenes = [
        (float(start.get_seconds()), float(end.get_seconds()))
        for start, end in scene_manager.get_scene_list()
    ]

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"OpenCV could not decode video: {video_path}")
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    duration = frame_count / fps if fps > 0 and frame_count > 0 else float(video.duration.get_seconds())
    if duration <= 0:
        capture.release()
        raise RuntimeError(f"Video duration could not be read: {video_path}")

    samples = _select_samples(scenes, duration, fps, max_frames)
    frames_dir = asset_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    frames: list[dict[str, Any]] = []
    for ordinal, (timestamp, scene_index) in enumerate(samples):
        frame_index = round(timestamp * fps) if fps > 0 else 0
        capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = capture.read()
        if not ok or frame is None:
            continue
        original_height, original_width = frame.shape[:2]
        if original_width > max_width:
            resized_height = max(1, round(original_height * max_width / original_width))
            frame = cv2.resize(frame, (max_width, resized_height), interpolation=cv2.INTER_AREA)
        frame_name = f"frame_{ordinal:03d}_t{timestamp:08.3f}.jpg"
        frame_path = frames_dir / frame_name
        if not cv2.imwrite(str(frame_path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90]):
            continue
        frames.append(
            {
                "timestamp_seconds": round(timestamp, 3),
                "scene_index": scene_index,
                "file_path": str(frame_path.resolve()),
                "width": int(frame.shape[1]),
                "height": int(frame.shape[0]),
            }
        )
    capture.release()
    if not frames:
        raise RuntimeError(f"No frames could be extracted from: {video_path}")

    result = {
        "pipeline": CACHE_VERSION,
        "content_sha256": content_sha256,
        "media_path": str(video_path),
        "duration_seconds": round(duration, 3),
        "fps": round(fps, 3) if fps > 0 else None,
        "frame_count": frame_count or None,
        "source_width": width or None,
        "source_height": height or None,
        "scene_count": len(scenes),
        "scenes": [
            {"scene_index": index, "start_seconds": round(start, 3), "end_seconds": round(end, 3)}
            for index, (start, end) in enumerate(scenes)
        ],
        "frames": frames,
    }
    asset_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = metadata_path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(metadata_path)
    result["cache_metadata_path"] = str(metadata_path.resolve())
    return result


def read_video_ads(repo_root: Path) -> dict[str, list[str]]:
    """Map each dataset video path to its ad IDs using the supplied catalog."""
    database_path = repo_root / "dataset" / "ads.sqlite"
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT ad_id, media_path FROM ads WHERE media_path IS NOT NULL AND media_path != ''"
        ).fetchall()
    finally:
        connection.close()
    result: dict[str, list[str]] = {}
    for ad_id, media_path in rows:
        relative = str(media_path)
        if Path(relative).suffix.lower() in VIDEO_SUFFIXES:
            result.setdefault(relative, []).append(str(ad_id))
    return result


def build_dataset_manifest(
    repo_root: Path,
    *,
    max_frames: int = 40,
    max_width: int = 768,
    limit_videos: int | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    repo_root = repo_root.resolve()
    dataset_dir = repo_root / "dataset"
    cache_root = repo_root / "code" / ".cache" / "video_evidence"
    ad_ids_by_path = read_video_ads(repo_root)
    video_paths = sorted(
        path for path in (dataset_dir / "media").rglob("*")
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )
    if limit_videos is not None:
        video_paths = video_paths[:max(0, limit_videos)]

    records: list[dict[str, Any]] = []
    for video_path in video_paths:
        relative_path = video_path.relative_to(dataset_dir).as_posix()
        try:
            evidence = extract_video_evidence(
                video_path, cache_root, max_frames=max_frames, max_width=max_width
            )
            evidence["dataset_media_path"] = relative_path
            evidence["ad_ids"] = sorted(ad_ids_by_path.get(relative_path, []))
            records.append(evidence)
        except Exception as exc:
            records.append(
                {
                    "dataset_media_path": relative_path,
                    "ad_ids": sorted(ad_ids_by_path.get(relative_path, [])),
                    "status": "error",
                    "error": str(exc),
                }
            )

    manifest_path = cache_root / "manifest.jsonl"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = manifest_path.with_suffix(".tmp")
    with temporary_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary_path.replace(manifest_path)
    return manifest_path, records


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract cached shot-level evidence from campaign videos.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--max-frames-per-video", type=int, default=40)
    parser.add_argument("--max-width", type=int, default=768)
    parser.add_argument("--limit-videos", type=int)
    args = parser.parse_args()
    manifest_path, records = build_dataset_manifest(
        args.repo_root,
        max_frames=args.max_frames_per_video,
        max_width=args.max_width,
        limit_videos=args.limit_videos,
    )
    successful = sum(record.get("status") != "error" for record in records)
    frame_total = sum(len(record.get("frames", [])) for record in records)
    print(f"Processed {successful}/{len(records)} videos; extracted {frame_total} frames.")
    print(f"Manifest: {manifest_path}")
    if successful != len(records):
        print("Some videos failed; inspect their status and error fields in the manifest.")


if __name__ == "__main__":
    main()
