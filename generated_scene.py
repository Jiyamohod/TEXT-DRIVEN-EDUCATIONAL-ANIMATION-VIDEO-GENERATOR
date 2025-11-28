
from manim import *

class GenScene(Scene):
    def construct(self):
        # Fallback Error Scene
        banner = Rectangle(height=3, width=8, fill_color=RED, fill_opacity=0.2, color=RED)
        title = Text("System Notification", color=RED).move_to(UP)
        msg = Text(r"Rendering Failed...", font_size=24).next_to(title, DOWN)
        
        self.play(FadeIn(banner), Write(title))
        self.play(Write(msg))
        self.wait(2)
