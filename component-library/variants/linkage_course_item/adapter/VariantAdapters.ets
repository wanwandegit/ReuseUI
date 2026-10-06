import {
  VvLinkageClassifyItem, VvLinkageCourseItem, VvPictureThumbnail,
  VvPieBubbleAlign, VvPieButtonAlign, VvPieCardLayout, VvPieChatBubble,
  VvPieIconButton, VvPieImageCard, VvRankingHeader, VvRankingItem, VvScanCapsuleButton,
  VvScanLabel, VvShareFormItem
} from './InitialVisualVariants'

@Component
export struct HcPieIconButtonAdapter {
  @Prop icon: ResourceStr = ''
  @Prop label: string = ''
  @Prop vertical: boolean = true
  onClick: () => void = () => {}
  build() { VvPieIconButton({ icon: this.icon, description: this.label, alignMode: this.vertical ? VvPieButtonAlign.Vertical : VvPieButtonAlign.Horizontal, onPress: this.onClick }) }
}

@Component
export struct HcPieImageCardAdapter {
  @Prop image: ResourceStr = ''
  @Prop title: string = ''
  @Prop description: string = ''
  @Prop horizontal: boolean = false
  onClick: () => void = () => {}
  build() { VvPieImageCard({ image: this.image, title: this.title, description: this.description, layoutMode: this.horizontal ? VvPieCardLayout.Horizontal : VvPieCardLayout.Vertical, onPress: this.onClick }) }
}

@Component
export struct HcPieMessageAdapter {
  @Prop text: string = ''
  @Prop sender: string = ''
  @Prop time: string = ''
  @Prop outgoing: boolean = false
  @Prop avatar: ResourceStr = ''
  build() { VvPieChatBubble({ message: this.text, sender: this.sender, timeText: this.time, avatar: this.avatar, bubbleAlign: this.outgoing ? VvPieBubbleAlign.Right : VvPieBubbleAlign.Left }) }
}

@Component
export struct HcScanButtonAdapter {
  @Prop text: ResourceStr = ''
  @Prop compact: boolean = true
  onClick: () => void = () => {}
  build() { VvScanCapsuleButton({ text: this.text, compactWidth: this.compact, onPress: this.onClick }) }
}

@Component
export struct HcRankingItemAdapter {
  @Prop rank: number = 1
  @Prop title: string = ''
  @Prop score: string = ''
  @Prop selected: boolean = false
  onClick: () => void = () => {}
  build() { VvRankingItem({ index: this.rank, name: this.title, vote: this.score, selected: this.selected, onPress: this.onClick }) }
}

@Component
export struct HcCourseCardAdapter {
  @Prop image: ResourceStr = ''
  @Prop title: string = ''
  @Prop price: number = 0
  onClick: () => void = () => {}
  build() { VvLinkageCourseItem({ image: this.image, courseName: this.title, price: this.price, onPress: this.onClick }) }
}

export { VvScanLabel, VvShareFormItem, VvPictureThumbnail,
  VvRankingHeader, VvLinkageClassifyItem }
