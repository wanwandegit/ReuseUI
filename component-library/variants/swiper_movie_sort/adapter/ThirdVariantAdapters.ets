import {
  VvApplicationFileTab, VvCommunityHotListItem, VvMovieSort, VvPedometerCurrentSituation, VvPictureSort
} from './ThirdVisualVariants'

@Component
export struct HcHotRankingAdapter {
  @Prop rank: number = 1
  @Prop image: ResourceStr = ''
  @Prop title: ResourceStr = ''
  @Prop subtitle: ResourceStr = ''
  @Prop metric: ResourceStr = ''
  @Prop expanded: boolean = false
  onClick: () => void = () => {}
  build() { VvCommunityHotListItem({ rank: this.rank, icon: this.image, title: this.title,
    content: this.subtitle, clickCount: this.metric, showDetail: this.expanded, onPress: this.onClick }) }
}

@Component
export struct HcMediaGridAdapter {
  @Prop title: ResourceStr = ''
  @Prop images: ResourceStr[] = []
  @Prop columns: number = 2
  build() {
    if (this.columns === 3) { VvMovieSort({ title: this.title, images: this.images }) }
    else { VvPictureSort({ title: this.title, images: this.images }) }
  }
}

export { VvPedometerCurrentSituation, VvApplicationFileTab }
