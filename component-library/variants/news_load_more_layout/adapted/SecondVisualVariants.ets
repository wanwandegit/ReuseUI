/*
 * Visual-preserving migrations derived from the original OpenHarmony samples.
 * Original source snapshots are kept under variants/<id>/original.
 * Only application services, singleton state and view-model ownership are replaced by parameters.
 */

@Component
export struct VvScanLoading {
  @Prop text: ResourceStr = '正在加载相册…'
  @Prop panelHeight: number = 260
  @Prop progressColor: ResourceColor = '#99FFFFFF'
  @Prop textColor: ResourceColor = '#99FFFFFF'
  build() {
    Column() {
      Column() {
        LoadingProgress().color(this.progressColor).width(72).height(72)
        Text(this.text).fontFamily('HarmonyHeiTi').fontSize(14).fontWeight(FontWeight.Regular)
          .textAlign(TextAlign.Center).fontColor(this.textColor).lineHeight(19).margin({ top: 16 })
      }.height(this.panelHeight).offset({ y: -36 })
    }.justifyContent(FlexAlign.End).width('100%').height('100%').backgroundColor(Color.Black)
  }
}

@Component
export struct VvScanTitle {
  @Prop singleTitle: ResourceStr = '扫描条码'
  @Prop multipleTitle: ResourceStr = '选择扫描结果'
  @Prop resultCount: number = 0
  @Prop compact: boolean = true
  @Prop titleColor: ResourceColor = Color.White
  @Prop marginTop: number = 16
  build() {
    Column() {
      Text(this.resultCount > 1 ? this.multipleTitle : this.singleTitle)
        .textAlign(TextAlign.Center).fontFamily('HarmonyHeiTi').fontWeight(FontWeight.Regular)
        .fontColor(this.titleColor).fontSize(20).maxLines(2)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width(this.compact ? 'calc(100% - 96vp)' : '100%')
        .constraintSize({ maxWidth: this.compact ? 'calc(100% - 96vp)' : 460 })
    }.alignItems(HorizontalAlign.Center).margin({ top: this.marginTop })
      .padding({ left: 16, right: 16 }).width('100%')
  }
}

@Component
export struct VvNewsTabBar {
  @Prop labels: string[] = ['推荐', '科技', '体育', '生活']
  @Prop selectedIndex: number = 0
  @Prop textColor: ResourceColor = '#182431'
  onChange: (index: number) => void = () => {}
  build() {
    Scroll() {
      Row() {
        ForEach(this.labels, (label: string, index: number) => {
          Column() {
            Text(label).height('100%').padding({ left: 14, right: 14 })
              .fontSize(this.selectedIndex === index ? 18 : 15)
              .fontWeight(this.selectedIndex === index ? FontWeight.Bold : FontWeight.Regular)
              .fontColor(this.textColor)
            Rect().height(3).width(22).radius(2)
              .fill(this.selectedIndex === index ? '#1677FF' : Color.Transparent)
          }.height(48).justifyContent(FlexAlign.End).onClick(() => this.onChange(index))
        })
      }.height(48)
    }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).width('100%')
  }
}

@Component
export struct VvNewsRefreshLoadState {
  @Prop icon: ResourceStr = ''
  @Prop text: ResourceStr = '下拉刷新'
  @Prop stateHeight: number = 56
  @Prop visible: boolean = true
  build() {
    Row() {
      if (this.icon !== '') { Image(this.icon).width(24).height(24) }
      Text(this.text).margin({ left: this.icon === '' ? 0 : 8, bottom: 2 })
        .fontSize(14).textAlign(TextAlign.Center).fontColor('#667085')
    }.clip(true).width('100%').justifyContent(FlexAlign.Center).height(this.visible ? this.stateHeight : 0)
  }
}

@Component
export struct VvNewsLoadMore {
  @Prop icon: ResourceStr = ''
  @Prop text: ResourceStr = '正在加载更多'
  @Prop visible: boolean = true
  build() { VvNewsRefreshLoadState({ icon: this.icon, text: this.text, visible: this.visible }) }
}

@Component
export struct VvWaterSwiper {
  @Prop images: ResourceStr[] = []
  @Prop imageHeight: number = 164
  @Prop radius: number = 16
  @Prop autoPlay: boolean = true
  private indicator: DotIndicator = new DotIndicator().selectedColor('#E84026')
  build() {
    Swiper() {
      ForEach(this.images, (item: ResourceStr) => {
        Image(item).width('100%').height(this.imageHeight).borderRadius(this.radius)
          .objectFit(ImageFit.Cover).backgroundColor(Color.White)
      })
      if (this.images.length === 0) {
        Column() { Text('Banner').fontSize(24).fontWeight(FontWeight.Bold).fontColor('#FFFFFF') }
          .width('100%').height(this.imageHeight).borderRadius(this.radius)
          .backgroundColor('#E84026').justifyContent(FlexAlign.Center)
      }
    }.indicator(this.indicator).autoPlay(this.autoPlay).itemSpace(0).width('100%').displayCount(1)
      .margin({ top: 8, bottom: 12 })
  }
}

@Component
export struct VvWaterFlowItem {
  @Prop image: ResourceStr = ''
  @Prop title: ResourceStr = '精选商品'
  @Prop discount: ResourceStr = '限时优惠'
  @Prop price: ResourceStr = '¥99.00'
  @Prop promotion: ResourceStr = '促销'
  @Prop bonus: ResourceStr = '积分'
  @Prop accentColor: ResourceColor = '#E84026'
  onPress: () => void = () => {}
  build() {
    Column() {
      if (this.image !== '') {
        Image(this.image).width('100%').height(132).objectFit(ImageFit.Contain).margin({ top: 8, bottom: 8 })
      } else {
        Column() { Text('商品图').fontColor('#98A2B3') }.width('100%').height(132)
          .justifyContent(FlexAlign.Center).backgroundColor('#F2F4F7').margin({ top: 8, bottom: 8 })
      }
      Text(this.title).fontSize(14).fontColor(Color.Black).fontWeight(FontWeight.Normal).alignSelf(ItemAlign.Start)
      Text(this.discount).fontSize(12).fontColor(Color.Black).fontWeight(FontWeight.Normal).opacity(0.6)
        .alignSelf(ItemAlign.Start).margin({ bottom: 5 })
      Text(this.price).fontSize(18).fontColor(this.accentColor).fontWeight(FontWeight.Normal)
        .alignSelf(ItemAlign.Start).lineHeight(24)
      Row() {
        if (this.promotion !== '') {
          Text(this.promotion).height(20).fontSize(10).fontColor(Color.White).borderRadius(3)
            .backgroundColor(this.accentColor).padding({ left: 5, right: 5 }).margin({ top: 4, right: 6 })
        }
        if (this.bonus !== '') {
          Text(this.bonus).height(20).fontSize(10).fontColor(this.accentColor).borderRadius(3)
            .borderWidth(1).borderColor(this.accentColor).padding({ left: 5, right: 5 }).margin({ top: 4 })
        }
      }.width('100%').justifyContent(FlexAlign.Start)
    }.borderRadius(12).backgroundColor(Color.White).padding({ left: 12, right: 12, bottom: 12 })
      .onClick(this.onPress)
  }
}

@Component
export struct VvSwiperTopBar {
  @Prop labels: string[] = ['精选', '图片', '电影']
  @Prop selectedIndex: number = 0
  onChange: (index: number) => void = () => {}
  build() {
    Row({ space: 28 }) {
      ForEach(this.labels, (item: string, index: number) => {
        Text(item).fontSize(this.selectedIndex === index ? 22 : 16).fontColor(Color.Black)
          .textAlign(TextAlign.Center)
          .fontWeight(this.selectedIndex === index ? FontWeight.Bold : FontWeight.Regular)
          .onClick(() => this.onChange(index))
      })
    }.margin({ left: 20 }).width('100%').height(52)
  }
}

@Component
export struct VvSwiperDescription {
  @Prop title: ResourceStr = '电影标题'
  @Prop description: ResourceStr = '这是一段电影内容说明，用于保留原示例的两级文本布局。'
  @Prop textColor: ResourceColor = Color.White
  build() {
    Column() {
      Text(this.title).fontSize(22).fontWeight(FontWeight.Normal).fontColor(this.textColor)
        .textAlign(TextAlign.Center).margin(8)
      Text(this.description).fontSize(14).fontWeight(FontWeight.Lighter).fontColor(this.textColor)
        .textAlign(TextAlign.Center).margin(8).opacity(0.7)
    }.height(120).width('100%').alignItems(HorizontalAlign.Start).padding({ left: 12, right: 12 })
  }
}
