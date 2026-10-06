# Adapter Layer Conventions

1. Visual-variant components are prefixed with `Vv`; their `build()` retains the original component's layout hierarchy, visual styles, and key interactions.
2. Unified adapters for a category are named `Hc...Adapter` and only perform field and event mapping; they do not copy or rewrite the visual tree.
3. Images, icons, and text all use `ResourceStr`; colors use `ResourceColor`; business behavior is exposed through `onClick/onChange/onPress` callbacks.
4. Reusable components must not access databases, routing, networking, AppStorage/PersistentStorage, or business singletons directly.
5. A single category may keep multiple visual variants; for example, both the news tab bar and the Swiper top bar can be invoked through the tab adapter, yet they remain two separate appearances.
6. Only visual variants that compile against API 23 can be marked `api23_verified`.
