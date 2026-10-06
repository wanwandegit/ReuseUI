import { VvAchievementGrid, VvBreadcrumbItem, VvCampusBuildingInfo, VvLoginBrandHeader, VvLoginFormPanel, VvMediaBanner, VvMusicControlArea, VvMusicPlayList,
  VvNewsCard, VvPedometerCompletion, VvPieBreadcrumb, VvScanPickerDialog, VvSongItem,
  VvVideoShortcutStrip } from './FifthVisualVariants'

@Component export struct HcBreadcrumbVariantAdapter {
  @Prop labels: string[] = []
  onSelect: (index: number) => void = () => {}
  private toItems(): VvBreadcrumbItem[] { return this.labels.map((label: string) => new VvBreadcrumbItem(label)) }
  build() { VvPieBreadcrumb({ items: this.toItems(), onItemClick: this.onSelect }) }
}

@Component export struct HcMediaControlsVariantAdapter {
  @Prop progress: number = 0
  @Prop playing: boolean = false
  onProgressChange: (value: number) => void = () => {}
  onPlayPause: () => void = () => {}
  build() { VvMusicControlArea({ progress: this.progress, playing: this.playing,
    onProgressChange: this.onProgressChange, onPlayPause: this.onPlayPause }) }
}
@Component export struct HcNewsCardVariantAdapter {
  @Prop title: ResourceStr = ''
  @Prop description: ResourceStr = ''
  @Prop images: ResourceStr[] = []
  onClick: () => void = () => {}
  build() { VvNewsCard({ title: this.title, content: this.description, images: this.images, onPress: this.onClick }) }
}

@Component export struct HcLoginPanelVariantAdapter {
  onLogin: (account: string, password: string) => void = () => {}
  build() { Column() { VvLoginBrandHeader(); VvLoginFormPanel({ onLogin: this.onLogin }) } }
}

export { VvAchievementGrid, VvCampusBuildingInfo, VvLoginBrandHeader, VvLoginFormPanel, VvMediaBanner,
  VvMusicPlayList, VvPedometerCompletion, VvScanPickerDialog, VvSongItem, VvVideoShortcutStrip }
