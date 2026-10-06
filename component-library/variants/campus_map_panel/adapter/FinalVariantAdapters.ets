import { VvCampusImageDialog, VvCampusMapPanel, VvCampusSwiperCard, VvCampusTransitRoutes, VvCampusZoneCarousel, VvCropRatioSelector, VvHealthCheckInDialog,
  VvHealthTaskEditor, VvImageRotationControls, VvLotteryWheel } from './FinalVisualVariants'

@Component export struct HcCampusPanelAdapter {
  @Prop mode: string = 'positions'
  build() {
    if (this.mode === 'routes') { VvCampusTransitRoutes() }
    else if (this.mode === 'zones') { VvCampusZoneCarousel() }
    else { VvCampusMapPanel() }
  }
}

@Component export struct HcImageEditControlsAdapter {
  @Prop mode: string = 'crop'
  build() { if (this.mode === 'rotation') { VvImageRotationControls() } else { VvCropRatioSelector() } }
}

@Component export struct HcHealthTaskVariantAdapter {
  @Prop dialog: boolean = false
  build() { if (this.dialog) { VvHealthCheckInDialog() } else { VvHealthTaskEditor() } }
}

export { VvCampusImageDialog, VvCampusSwiperCard, VvLotteryWheel }
