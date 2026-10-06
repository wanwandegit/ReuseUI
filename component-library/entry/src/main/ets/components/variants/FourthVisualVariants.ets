/* Batch 04: visual-preserving variants with app ownership replaced by parameters and callbacks. */

@Component
export struct VvConversationItem {
  @Prop avatar: ResourceStr = ''
  @Prop name: ResourceStr = '联系人'
  @Prop message: ResourceStr = '最近一条消息内容'
  @Prop time: ResourceStr = '10:28'
  onPress: () => void = () => {}
  build() {
    Flex({ alignItems: ItemAlign.Center, justifyContent: FlexAlign.SpaceBetween }) {
      if (this.avatar !== '') { Image(this.avatar).height(48).width(48).borderRadius(24) }
      else { Column() { Text('A').fontColor(Color.White).fontWeight(FontWeight.Bold) }.width(48).height(48)
        .borderRadius(24).backgroundColor('#5B6BF9').justifyContent(FlexAlign.Center) }
      Flex({ direction: FlexDirection.Column, justifyContent: FlexAlign.Center }) {
        Text(this.name).fontSize(16).fontWeight(500).lineHeight(22).fontFamily('HarmonyHeiTi-Medium')
        Text(this.message).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).fontSize(14)
          .fontWeight(400).lineHeight(20).fontFamily('HarmonyHeiTi').fontColor(Color.Grey).width('100%')
      }.flexShrink(1).margin({ left: 12 }).layoutWeight(1)
      Text(this.time).fontWeight(400).fontSize(10).fontColor(Color.Grey).width(45).textAlign(TextAlign.End)
        .margin({ left: 8 })
    }.width('100%').padding(10).onClick(this.onPress)
  }
}

@Component
export struct VvConversationComposer {
  @Prop emojiIcon: ResourceStr = $r('app.media.vv_message_emoji')
  @Prop addIcon: ResourceStr = $r('app.media.vv_message_add')
  @Prop placeholder: ResourceStr = '输入消息'
  @State text: string = ''
  onEmoji: () => void = () => {}
  onAdd: () => void = () => {}
  onTextChange: (value: string) => void = () => {}
  build() {
    Flex({ alignItems: ItemAlign.Center }) {
      Button() { if (this.emojiIcon !== '') { Image(this.emojiIcon).width(24).height(24) } else { Text('☺').fontSize(23) } }
        .width(42).height(42).backgroundColor(Color.Transparent).onClick(this.onEmoji)
      TextInput({ text: this.text, placeholder: this.placeholder }).layoutWeight(1).height(40)
        .backgroundColor(Color.White).borderRadius(20).padding({ left: 14, right: 14 })
        .onChange((value: string) => { this.text = value; this.onTextChange(value) })
      Button() { if (this.addIcon !== '') { Image(this.addIcon).width(24).height(24) } else { Text('+').fontSize(25) } }
        .width(42).height(42).backgroundColor(Color.Transparent).onClick(this.onAdd)
    }.width('100%').height(58).padding({ left: 4, right: 4 }).backgroundColor('#F2F4F7')
  }
}

@Component
export struct VvCommunitySearchBar {
  @Prop compact: boolean = false
  @Prop searchIcon: ResourceStr = $r('app.media.vv_search')
  @Prop voiceIcon: ResourceStr = $r('app.media.vv_voice')
  @Prop placeholder: ResourceStr = '搜索社区内容'
  @State query: string = ''
  onSearch: (value: string) => void = () => {}
  build() {
    if (this.compact) {
      Button() { if (this.searchIcon !== '') { Image(this.searchIcon).width(22).height(22) } else { Text('⌕').fontSize(24) } }
        .width(40).height(40).borderRadius(20).backgroundColor(Color.Transparent).onClick(() => this.onSearch(this.query))
    } else {
      Row() {
        if (this.searchIcon !== '') { Image(this.searchIcon).height(20).width(20).margin({ left: 12 }) }
        else { Text('⌕').fontSize(22).margin({ left: 12 }) }
        TextInput({ text: this.query, placeholder: this.placeholder }).layoutWeight(1).backgroundColor(Color.Transparent)
          .padding({ left: 5 }).margin({ left: 5 }).onChange((value: string) => { this.query = value })
        if (this.voiceIcon !== '') { Image(this.voiceIcon).height(20).width(20).margin({ right: 12 }) }
        else { Text('◉').fontSize(16).fontColor('#667085').margin({ right: 12 }) }
      }.backgroundColor(Color.White).borderRadius(20).borderWidth(1).borderColor('#EAECF0')
        .height(42).width('100%').opacity(0.95).onClick(() => this.onSearch(this.query))
    }
  }
}

@Component
export struct VvCommunityHotTitle {
  @Prop firstLabel: ResourceStr = '发现'
  @Prop secondLabel: ResourceStr = '关注'
  @Prop firstSelected: boolean = true
  @Prop compactSearch: boolean = true
  onChange: (first: boolean) => void = () => {}
  build() {
    Column() {
      Stack({ alignContent: Alignment.End }) {
        Row() {
          Text(this.firstLabel).fontSize(this.firstSelected ? 22 : 18).fontWeight(500).fontColor(Color.Black)
            .opacity(this.firstSelected ? 1 : 0.55).onClick(() => this.onChange(true))
          Text(this.secondLabel).fontSize(this.firstSelected ? 18 : 22).fontWeight(500).fontColor(Color.Black)
            .margin({ left: 28 }).opacity(this.firstSelected ? 0.55 : 1).onClick(() => this.onChange(false))
        }.width('100%').height('100%').justifyContent(FlexAlign.Center)
        VvCommunitySearchBar({ compact: this.compactSearch }).width(this.compactSearch ? 42 : 180)
      }.width('100%').height(58).padding({ left: 12, right: 12 })
    }.height(58).borderColor('#EAECF0').borderWidth({ bottom: 1 })
  }
}

@Component
export struct VvWaterSearch {
  @Prop icon: ResourceStr = $r('app.media.vv_water_search')
  @Prop text: ResourceStr = '搜索商品'
  onPress: () => void = () => {}
  build() { Row() {
    if (this.icon !== '') { Image(this.icon).width(18).height(18).margin({ left: 14, right: 10 }) }
    else { Text('⌕').fontSize(22).margin({ left: 14, right: 10 }) }
    Text(this.text).fontSize(14).fontColor(Color.Black).opacity(0.6).fontWeight(FontWeight.Normal)
  }.width('100%').height(44).borderRadius(22).backgroundColor(Color.White).margin({ top: 8 }).onClick(this.onPress) }
}

@Component
export struct VvWaterClassify {
  @Prop labels: string[] = ['推荐', '手机', '数码']
  @Prop selectedIndex: number = 0
  @Prop moreLabel: ResourceStr = '分类'
  onChange: (index: number) => void = () => {}
  build() { Flex({ justifyContent: FlexAlign.SpaceBetween }) {
    ForEach(this.labels, (item: string, index: number) => { Text(item).fontSize(16)
      .opacity(this.selectedIndex === index ? 1 : 0.72).fontWeight(this.selectedIndex === index ? 500 : 400)
      .fontColor(Color.White).onClick(() => this.onChange(index)) })
    Row() { Divider().vertical(true).height(18).color('#99FFFFFF'); Text('⋮').fontSize(18).fontColor(Color.White)
      .margin({ left: 9, right: 5 }); Text(this.moreLabel).fontSize(16).fontColor(Color.White).opacity(0.8) }
      .onClick(() => this.onChange(-1))
  }.width('100%').margin({ top: 12 }) }
}

@Component
export struct VvRankingTitle {
  @Prop title: ResourceStr = '排行榜'
  @Prop backIcon: ResourceStr = $r('app.media.vv_rank_back')
  @Prop refreshIcon: ResourceStr = $r('app.media.vv_rank_refresh')
  onBack: () => void = () => {}
  onRefresh: () => void = () => {}
  build() { Row() {
    Row() { Button() { if (this.backIcon !== '') { Image(this.backIcon).width(24).height(24) } else { Text('‹').fontSize(32) } }
      .width(36).height(36).backgroundColor(Color.Transparent).onClick(this.onBack); Text(this.title).fontSize(22) }
      .layoutWeight(1).height('100%').justifyContent(FlexAlign.Start)
    Button() { if (this.refreshIcon !== '') { Image(this.refreshIcon).width(22).height(22) } else { Text('↻').fontSize(22) } }
      .width(36).height(36).backgroundColor(Color.Transparent).onClick(this.onRefresh)
  }.width('100%').padding({ left: 12, right: 12 }).margin({ top: 8 }).height(52).justifyContent(FlexAlign.SpaceAround) }
}

@Component
export struct VvBipolarSlider {
  @Prop currentValue: number = 0
  @Prop trackWidth: number = 300
  @Prop activeColor: ResourceColor = '#315EFB'
  onChange: (value: number) => void = () => {}
  build() { Column() {
    Slider({ value: this.currentValue, min: -100, max: 100, step: 1, style: SliderStyle.OutSet })
      .width(this.trackWidth).blockColor(Color.White).trackColor('#1C1C1D').selectedColor(this.activeColor)
      .onChange((value: number) => this.onChange(Math.round(value)))
    Row() { Text('-100').fontSize(10).fontColor('#98A2B3'); Text('0').fontSize(10).fontColor('#98A2B3');
      Text('100').fontSize(10).fontColor('#98A2B3') }.width(this.trackWidth).justifyContent(FlexAlign.SpaceBetween)
  }.width('100%').alignItems(HorizontalAlign.Center) }
}

@Component
export struct VvCartProductItem {
  @Prop image: ResourceStr = ''
  @Prop name: ResourceStr = 'Matterhorn'
  @Prop category: ResourceStr = '旅行'
  @Prop price: number = 28898
  @Prop count: number = 1
  @Prop checked: boolean = false
  onCheckedChange: (checked: boolean) => void = () => {}
  onCountChange: (delta: number) => void = () => {}
  build() { Row() {
    Column() { Row() { Checkbox().select(this.checked).width(20).height(20).margin(2)
      .onChange((value: boolean) => this.onCheckedChange(value));
      if (this.image !== '') { Image(this.image).width(76).height(76).borderRadius(16).margin({ left: 12 }) }
      else { Column() { Text('图').fontColor('#98A2B3') }.width(76).height(76).borderRadius(16)
        .backgroundColor('#F2F4F7').margin({ left: 12 }).justifyContent(FlexAlign.Center) } } }.width(112)
    Column() { Row() { Column() { Text(this.name).height(21).fontColor('#E6000000').fontSize(16).fontWeight(500)
      Text(this.category).height(16).fontColor('#66000000').fontSize(12).fontWeight(400) }.alignItems(HorizontalAlign.Start) }
      Row() { Row() { Text('￥').fontColor('#E6000000').fontWeight(700).fontSize(12).margin({ top: 4 });
        Text(`${this.price}`).fontColor('#E6000000').fontWeight(700).fontSize(16) }.layoutWeight(1)
        Row() { Button('-').width(30).height(30).borderRadius(15).backgroundColor(Color.White).fontColor('#0A59F7')
          .enabled(this.count > 0).onClick(() => this.onCountChange(-1)); Text(`${this.count}`).width(30).height(30)
          .textAlign(TextAlign.Center); Button('+').width(30).height(30).borderRadius(15).backgroundColor(Color.White)
          .fontColor('#0A59F7').onClick(() => this.onCountChange(1)) }
      }.height(30).margin({ top: 17 }).justifyContent(FlexAlign.SpaceBetween)
    }.layoutWeight(1).margin({ left: 12 }).alignItems(HorizontalAlign.Start)
  }.width('100%').height(104).borderRadius(16).padding(12).backgroundColor(Color.White) }
}

@Component
export struct VvCartCheckout {
  @Prop buyCount: number = 0
  @Prop money: number = 0
  @Prop allChecked: boolean = false
  onAllChecked: (checked: boolean) => void = () => {}
  onCheckout: () => void = () => {}
  build() { Row() {
    Row() { Checkbox().select(this.allChecked).width(20).height(20).margin({ left: 2, right: 5 })
      .onChange((value: boolean) => this.onAllChecked(value)); Text('全选').fontSize(16).fontWeight(400) }.width(80).height(24)
    Row() { Text('总计').fontSize(14).fontWeight(400); Text('￥').fontSize(14).fontWeight(500).fontColor('#0A59F7');
      Text(`${this.money}`).fontSize(18).fontWeight(500).fontColor('#0A59F7').margin({ right: 9 });
      Button(`结算 (${this.buyCount})`).width(120).height(40).fontSize(18).fontWeight(500).onClick(this.onCheckout) }
  }.width('100%').justifyContent(FlexAlign.SpaceBetween).backgroundColor('#CCF1F3F5')
    .padding({ left: 16, right: 16, top: 8, bottom: 12 }) }
}

@Component
export struct VvWeekCalendar {
  @Prop monthText: ResourceStr = '2026年8月'
  @Prop weekLabels: string[] = ['一', '二', '三', '四', '五', '六', '日']
  @Prop progress: number[] = [1, 0, 1, 1, 0, 0, 0]
  @Prop selectedDay: number = 0
  onPrevious: () => void = () => {}
  onNext: () => void = () => {}
  onSelect: (index: number) => void = () => {}
  build() { Column() { Row() { Button('‹').width(32).height(32).backgroundColor(Color.Transparent).fontColor('#667085')
    .onClick(this.onPrevious); Text(this.monthText).fontWeight(FontWeight.Regular).fontColor('#182431').fontSize(14)
      .padding({ left: 14, right: 14 }); Button('›').width(32).height(32).backgroundColor(Color.Transparent)
      .fontColor('#667085').onClick(this.onNext) }.justifyContent(FlexAlign.Center)
    Row() { ForEach(this.weekLabels, (label: string, index: number) => { Column() { Text(label).fontSize(12)
      .fontColor(this.selectedDay === index ? '#315EFB' : '#667085'); Divider().margin({ top: 2, bottom: 4 })
      .width(12).color('#315EFB').visibility(this.selectedDay === index ? Visibility.Visible : Visibility.Hidden)
      Stack() { Circle().width(28).height(28).fill('#F2F4F7'); Text(this.progress[index] > 0 ? '✓' : '○')
        .fontSize(15).fontColor(this.progress[index] > 0 ? '#315EFB' : '#98A2B3') } }.layoutWeight(1)
      .justifyContent(FlexAlign.SpaceBetween).onClick(() => this.onSelect(index)) }) }.width('100%')
  }.width('100%').height(150).justifyContent(FlexAlign.SpaceEvenly).borderRadius(18).backgroundColor(Color.White).padding(12) }
}

@Component
export struct VvPrizeDialogContent {
  @Prop image: ResourceStr = ''
  @Prop message: ResourceStr = '恭喜获得奖品！'
  @Prop confirmText: ResourceStr = '确定'
  onConfirm: () => void = () => {}
  build() { Column() {
    if (this.image !== '') { Image(this.image).width(96).height(96).margin({ top: 18, bottom: 12 }).rotate({ angle: -8 }) }
    else { Text('🎁').fontSize(70).margin({ top: 18, bottom: 12 }).rotate({ angle: -8 }) }
    Text(this.message).fontSize(18).textAlign(TextAlign.Center).margin({ bottom: 20 })
    Text(this.confirmText).fontColor('#315EFB').fontWeight(600).fontSize(18).textAlign(TextAlign.Center)
      .onClick(this.onConfirm)
  }.backgroundColor(Color.White).width('100%').height(220).borderRadius(20).justifyContent(FlexAlign.Center) }
}
