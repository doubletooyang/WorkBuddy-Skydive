"""Tests for DPI-aware capture, coordinate mapping, and Set-of-Mark rendering."""

from PIL import Image

from workbuddy_skydive.vision import (
    UIElement,
    capture_screen_observation,
    list_visible_windows,
    render_som_overlay_on_image,
)


def test_render_som_overlay() -> None:
    img = Image.new("RGB", (640, 480), color=(30, 30, 30))
    el = UIElement(id=1, name="保存", control_type="ButtonControl", bbox=(100, 100, 300, 200))
    out = render_som_overlay_on_image(img, [el], monitor_bounds=(0, 0, 1280, 960))
    assert out.size == img.size
    # Ensure pixels actually changed where box/badge was drawn
    assert out.tobytes() != img.tobytes()


def test_live_capture_and_coordinate_mapping() -> None:
    obs = capture_screen_observation(include_uia=True, draw_som=True, max_width=1280)
    assert obs.monitor_bounds[2] > 0 and obs.monitor_bounds[3] > 0
    assert obs.image_size[0] <= 1280
    assert len(obs.image_jpeg_bytes) > 1000

    # Roundtrip center coordinate mapping
    img_cx, img_cy = obs.image_size[0] // 2, obs.image_size[1] // 2
    px, py = obs.image_to_physical(img_cx, img_cy)
    exp_cx = obs.monitor_bounds[0] + obs.monitor_bounds[2] // 2
    exp_cy = obs.monitor_bounds[1] + obs.monitor_bounds[3] // 2
    assert abs(px - exp_cx) <= 4
    assert abs(py - exp_cy) <= 4

    summary = obs.som_summary_text()
    assert "Physical Monitor:" in summary
    assert isinstance(list_visible_windows(limit=5), list)
