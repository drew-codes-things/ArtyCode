from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.layout import Layout

from arty_cli.context_slider import PAGE_STEPS, Slider


def key_bindings(slider: Slider) -> KeyBindings:
    keys = KeyBindings()
    for names, step in ((("left", "h"), -1), (("right", "l"), 1), (("pageup",), -PAGE_STEPS),
                        (("pagedown",), PAGE_STEPS)):
        for name in names:
            keys.add(name)(lambda event, step=step: slider.move(step))
    keys.add("home")(lambda event: slider.jump(to_auto=True))
    keys.add("end")(lambda event: slider.jump(to_auto=False))
    keys.add("enter")(lambda event: event.app.exit(result=True))
    for name in ("escape", "c-c", "q"):
        keys.add(name, eager=True)(lambda event: event.app.exit(result=False))
    return keys


def ask(slider: Slider, **application_options) -> bool:
    def shown():
        return [("", "\n".join(slider.lines()))]

    layout = Layout(Window(FormattedTextControl(shown), always_hide_cursor=True, dont_extend_height=True))
    application = Application(layout=layout, key_bindings=key_bindings(slider), full_screen=False,
                              erase_when_done=True, **application_options)
    return bool(application.run())
