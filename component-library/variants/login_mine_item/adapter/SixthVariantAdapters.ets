import { VvCommunityBottomTabs, VvCommunityMicroBlog, VvHealthTargetTimePicker, VvHealthTaskList,
  VvHealthTaskTemplatePicker, VvImageAdjustmentTabs, VvMineProfileHeader, VvMineSettingItem,
  VvMusicAlbumHeader, VvPieHamburgerMenu, VvPublicFilesPanel, VvRecommendedVideoGrid,
  VvShortVideoActionRail, VvStepGoalDialog, VvZoomableImage } from './SixthVisualVariants'

@Component export struct HcMenuVariantAdapter { @Prop labels: string[] = []; @Prop expanded: boolean = true;
  onToggle: () => void = () => {}; onSelect: (index: number) => void = () => {};
  build() { VvPieHamburgerMenu({ expanded: this.expanded, onToggle: this.onToggle, onSelect: this.onSelect }) } }
@Component export struct HcProfileHeaderVariantAdapter { @Prop image: ResourceStr = ''; @Prop title: ResourceStr = '';
  @Prop subtitle: ResourceStr = ''; onClick: () => void = () => {};
  build() { VvMineProfileHeader({ avatar: this.image, name: this.title, email: this.subtitle, onPress: this.onClick }) } }
@Component export struct HcSettingsItemVariantAdapter { @Prop title: ResourceStr = ''; @Prop enabled: boolean = false;
  onToggle: (value: boolean) => void = () => {}; build() { VvMineSettingItem({ title: this.title, switchEnabled: this.enabled,
    onToggle: this.onToggle }) } }
@Component export struct HcImageViewerVariantAdapter { @Prop image: ResourceStr = ''; build() { VvZoomableImage({ image: this.image }) } }

export { VvCommunityBottomTabs, VvCommunityMicroBlog, VvHealthTargetTimePicker, VvHealthTaskList,
  VvHealthTaskTemplatePicker, VvImageAdjustmentTabs, VvMusicAlbumHeader, VvPublicFilesPanel,
  VvRecommendedVideoGrid, VvShortVideoActionRail, VvStepGoalDialog }
