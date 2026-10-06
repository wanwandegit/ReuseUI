import { VvBirthDatePickerDialog, VvDynamicRecordList, VvGenderChoiceDialog,
  VvHobbyMultiSelectDialog, VvKnockShareGuideCard, VvMasonryGrid, VvMusicMiniPlayer,
  VvSaveConfirmDialog, VvScanBottomBar, VvScanCodeOverlay, VvScanLineIndicator, VvScanMaskLayer } from './SeventhVisualVariants'

@Component export struct HcScanOverlayAdapter {
  build() { Stack() { VvScanMaskLayer(); VvScanLineIndicator(); VvScanCodeOverlay() }.width('100%').height(168) }
}

@Component export struct HcShareGuideAdapter {
  @Prop title: ResourceStr = ''
  @Prop description: ResourceStr = ''
  onNext: () => void = () => {}
  build() { VvKnockShareGuideCard({ title: this.title, description: this.description, onNext: this.onNext }) }
}

@Component export struct HcMiniPlayerVariantAdapter {
  @Prop image: ResourceStr = ''
  @Prop title: ResourceStr = ''
  @Prop subtitle: ResourceStr = ''
  @Prop playing: boolean = false
  onToggle: () => void = () => {}
  build() { VvMusicMiniPlayer({ cover: this.image, title: this.title, artist: this.subtitle,
    playing: this.playing, onPlayPause: this.onToggle }) }
}

@Component export struct HcChoiceDialogAdapter {
  @Prop mode: string = 'single'
  build() {
    if (this.mode === 'date') { VvBirthDatePickerDialog() }
    else if (this.mode === 'multi') { VvHobbyMultiSelectDialog() }
    else if (this.mode === 'confirm') { VvSaveConfirmDialog() }
    else { VvGenderChoiceDialog() }
  }
}

export { VvDynamicRecordList, VvMasonryGrid, VvScanBottomBar }
