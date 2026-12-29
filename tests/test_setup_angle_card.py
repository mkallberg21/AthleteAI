"""Before the camera starts, the athlete is told where the phone goes and taps OK.

A clip filmed from the wrong angle counts nothing however well the drill is
done (on labeled clips, a side plank filmed head-on timed 0 of 10 seconds), and
the athlete only found out afterwards. The capture screen now shows the angle
the drill asks for and waits for a tap before it opens the camera.
"""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "offdays" / "web" / "static"
CAPTURE = (STATIC / "capture.html").read_text(encoding="utf-8")


def open_capture() -> str:
    return CAPTURE.split("async function openCapture(drill) {", 1)[1].split("\nasync function ", 1)[0]


class TestTheSetupCard:

    def test_the_card_exists_with_an_ok_button(self):
        assert 'id="setup-card"' in CAPTURE and 'id="setup-ok"' in CAPTURE

    def test_it_starts_hidden(self):
        assert 'class="setup-card hidden" id="setup-card"' in CAPTURE

    def test_the_angle_comes_from_the_shared_reading(self):
        assert "cameraAngle" in CAPTURE.split("from './counter.js'", 1)[0].rsplit("import", 1)[1]
        assert "const angle = cameraAngle(drill);" in CAPTURE

    def test_all_three_angles_have_words(self):
        for title in ("Side-on to the phone", "Facing the phone", "Any angle"):
            assert title in CAPTURE

    def test_the_card_carries_the_camera_sentence(self):
        card = CAPTURE.split('id="setup-card"', 1)[1].split("</div>\n", 1)[0]
        card = CAPTURE.split('id="setup-card"', 1)[1].split('id="setup-ok"', 1)[1][:400]
        assert "The camera never records. Only the counts leave the phone." in card


class TestOncePerDrill:

    def test_a_drill_already_set_up_skips_the_card(self):
        fn = CAPTURE.split("function confirmSetup(drill) {", 1)[1]
        assert fn.lstrip().startswith("if (setupSeen(drill)) return Promise.resolve(true);")

    def test_it_is_remembered_only_when_ok_is_pressed(self):
        ok = CAPTURE.split("$('setup-ok').onclick = () => {", 1)[1].split("};", 1)[0]
        assert "markSetupSeen(drill);" in ok

    def test_new_setup_words_show_the_card_again(self):
        seen = CAPTURE.split("function setupSeen(drill) {", 1)[1].split("\n}", 1)[0]
        assert "=== (drill.setup_hint || '')" in seen

    def test_it_is_per_drill(self):
        assert "SETUP_SEEN_PREFIX + drill.key" in CAPTURE


class TestTheCameraWaitsForTheTap:

    def test_confirm_comes_before_the_camera_starts(self):
        body = open_capture()
        assert body.index("await confirmSetup(drill)") < body.index("Starting camera")

    def test_back_on_the_card_does_not_count_as_seen(self):
        back = CAPTURE.split("$('back').addEventListener('click', () => {", 1)[1].split("});", 1)[0]
        assert "markSetupSeen" not in back

    def test_back_on_the_card_opens_no_camera(self):
        body = open_capture()
        assert "if (!(await confirmSetup(drill))) return;" in body
        back = CAPTURE.split("$('back').addEventListener('click', () => {", 1)[1].split("});", 1)[0]
        assert "done(false)" in back
