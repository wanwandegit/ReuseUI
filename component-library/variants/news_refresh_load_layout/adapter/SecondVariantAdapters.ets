import {
  VvNewsLoadMore, VvNewsRefreshLoadState, VvNewsTabBar,
  VvScanLoading, VvScanTitle, VvSwiperDescription, VvSwiperTopBar, VvWaterFlowItem, VvWaterSwiper
} from './SecondVisualVariants'

@Component
export struct HcNewsStateAdapter {
  @Prop state: string = 'refresh'
  @Prop icon: ResourceStr = ''
  @Prop text: ResourceStr = ''
  @Prop visible: boolean = true
  build() {
    if (this.state === 'loadMore') {
      VvNewsLoadMore({ icon: this.icon, text: this.text === '' ? '正在加载更多' : this.text, visible: this.visible })
    } else {
      VvNewsRefreshLoadState({ icon: this.icon, text: this.text === '' ? '下拉刷新' : this.text, visible: this.visible })
    }
  }
}

@Component
export struct HcWaterProductAdapter {
  @Prop image: ResourceStr = ''
  @Prop title: ResourceStr = ''
  @Prop subtitle: ResourceStr = ''
  @Prop price: ResourceStr = ''
  @Prop primaryTag: ResourceStr = ''
  @Prop secondaryTag: ResourceStr = ''
  onClick: () => void = () => {}
  build() {
    VvWaterFlowItem({ image: this.image, title: this.title, discount: this.subtitle, price: this.price,
      promotion: this.primaryTag, bonus: this.secondaryTag, onPress: this.onClick })
  }
}

@Component
export struct HcContentTabsAdapter {
  @Prop labels: string[] = []
  @Prop selectedIndex: number = 0
  @Prop variant: string = 'news'
  onChange: (index: number) => void = () => {}
  build() {
    if (this.variant === 'swiper') {
      VvSwiperTopBar({ labels: this.labels, selectedIndex: this.selectedIndex, onChange: this.onChange })
    } else {
      VvNewsTabBar({ labels: this.labels, selectedIndex: this.selectedIndex, onChange: this.onChange })
    }
  }
}

export { VvScanLoading, VvScanTitle, VvNewsRefreshLoadState, VvWaterSwiper, VvSwiperDescription }
