/* Batch 06: union expansion. Only visually or interactively independent upstream variants are retained. */

export class VvMenuEntry {
  label: string = ''
  hasChildren: boolean = false
  constructor(label: string, hasChildren: boolean = false) { this.label = label; this.hasChildren = hasChildren }
}

@Component export struct VvPieHamburgerMenu {
  @Prop entries: VvMenuEntry[] = [new VvMenuEntry('新建', true), new VvMenuEntry('打开项目'), new VvMenuEntry('关闭项目')]
  @Prop expanded: boolean = true
  onToggle: () => void = () => {}
  onSelect: (index: number) => void = () => {}
  build() { Row({ space: 5 }) {
    Button('⠿').width(36).height(36).backgroundColor(Color.Transparent).fontColor('#242424').fontSize(21).onClick(this.onToggle)
    if (this.expanded) { Column() { ForEach(this.entries, (item: VvMenuEntry, index: number) => {
      Row() { Text(item.label).fontSize(15).fontColor('#353943'); Blank(); if (item.hasChildren) { Text('›').fontSize(28)
        .fontColor('#707782') } }.width(178).height(62).padding({ left: 20, right: 14 }).onClick(() => this.onSelect(index))
    }) }.padding({ top: 4, bottom: 4 }).backgroundColor(Color.White).borderRadius(5)
      .shadow({ radius: 15, color: '#25000000', offsetX: 0, offsetY: 4 }) }
  }.alignItems(VerticalAlign.Top) }
}

@Component export struct VvMusicAlbumHeader {
  @Prop cover: ResourceStr = ''
  @Prop collectionText: ResourceStr = '12.5万'
  @Prop title: ResourceStr = '独立民谣'
  @Prop description: ResourceStr = '歌单选取了一些比较受关注的民谣歌曲。'
  onAction: (index: number) => void = () => {}
  build() { Column() {
    Row() {
      Stack({ alignContent: Alignment.BottomStart }) {
        if (this.cover !== '') { Image(this.cover).width(112).height(112).objectFit(ImageFit.Cover).borderRadius(10) }
        else { Column() { Text('♪').fontSize(42).fontColor(Color.White) }.width(112).height(112).backgroundColor('#79B9C8')
          .borderRadius(10).justifyContent(FlexAlign.Center) }
        Text(this.collectionText).fontSize(10).fontColor(Color.White).margin({ left: 10, bottom: 8 })
      }
      Column() { Text(this.title).fontSize(17).fontColor('#526985').fontWeight(500); Text(this.description).fontSize(11)
        .fontColor('#8B9BAF').margin({ top: 10 }).maxLines(2) }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        .margin({ left: 16 })
    }.width('100%')
    Row() { ForEach([['♡','收藏'], ['⇩','下载'], ['•••','评论'], ['⌘','分享']], (item: string[], index: number) => {
      Column() { Text(item[0]).fontSize(24).fontColor('#526985'); Text(item[1]).fontSize(11).fontColor('#526985') }
        .onClick(() => this.onAction(index)) }) }.width('100%').justifyContent(FlexAlign.SpaceBetween).margin({ top: 18 })
  }.width('100%').padding(12).backgroundColor('#E8F0FB').borderRadius(14) }
}

export class VvVideoCardData {
  image: ResourceStr = ''
  title: string = ''
  description: string = ''
  rating: number = 0
  constructor(title: string, description: string, rating: number, image: ResourceStr = '') {
    this.title = title; this.description = description; this.rating = rating; this.image = image
  }
}

@Component export struct VvRecommendedVideoGrid {
  @Prop cards: VvVideoCardData[] = [new VvVideoCardData('建筑人文史迹', '欧洲建筑的历史责任在被刻取…', 7.8),
    new VvVideoCardData('生命之谜语', '小小世界的生存智慧是非常复…', 8.0),
    new VvVideoCardData('城市漫游', '沿着古老街道寻找时间痕迹', 7.9), new VvVideoCardData('蓝色世界', '海洋生命纪录', 8.4)]
  onSelect: (index: number) => void = () => {}
  build() { Grid() { ForEach(this.cards, (card: VvVideoCardData, index: number) => { GridItem() { Column() {
    Stack({ alignContent: Alignment.BottomEnd }) {
      if (card.image !== '') { Image(card.image).width('100%').height(76).objectFit(ImageFit.Cover).borderRadius(10) }
      else { Column() { Text(index % 2 === 0 ? 'CITY' : 'LIFE').fontColor(Color.White).fontWeight(600) }.width('100%')
        .height(76).backgroundColor(index % 2 === 0 ? '#616B72' : '#8FA9B2').borderRadius(10).justifyContent(FlexAlign.Center) }
      Text(`${card.rating}`).fontSize(8).fontColor(Color.White).padding({ left: 4, right: 4, top: 2, bottom: 2 })
        .backgroundColor('#76000000').borderRadius(4).margin(5)
    }.width('100%')
    Text(card.title).fontSize(12).fontWeight(500).maxLines(1).width('100%').margin({ top: 5 })
    Text(card.description).fontSize(9).fontColor('#8A8A8A').maxLines(1).width('100%')
  }.alignItems(HorizontalAlign.Start).onClick(() => this.onSelect(index)) } }) }.columnsTemplate('1fr 1fr').columnsGap(10)
    .rowsGap(12).width('100%').height(220) }
}

@Component export struct VvCommunityMicroBlog {
  @Prop avatar: ResourceStr = ''
  @Prop name: ResourceStr = '小鱼儿'
  @Prop subtitle: ResourceStr = '环保领域作者'
  @Prop content: ResourceStr = '亲近大海，领悟海，体会到了海的心声，海自然与你共鸣，无需可以强求，也无需费力搜寻。'
  @Prop following: boolean = false
  onFollow: () => void = () => {}
  onPress: () => void = () => {}
  build() { Column() {
    Row() { if (this.avatar !== '') { Image(this.avatar).width(38).height(38).borderRadius(19) }
      else { Circle().width(38).height(38).fill('#C8C4DD') }
      Column() { Text(this.name).fontSize(14).fontWeight(600); Text(this.subtitle).fontSize(9).fontColor('#8A8A8A') }
        .layoutWeight(1).alignItems(HorizontalAlign.Start).margin({ left: 8 })
      Button(this.following ? '已关注' : '+ 关注').height(28).borderRadius(14).fontSize(11).fontColor('#1664D9')
        .backgroundColor('#EEF5FF').onClick(this.onFollow) }
    Text(this.content).fontSize(14).lineHeight(22).margin({ top: 8 }).width('100%')
  }.width('100%').padding(10).backgroundColor(Color.White).borderWidth({ bottom: 3 }).borderColor('#162751').onClick(this.onPress) }
}

export class VvBottomTabItem {
  icon: string = ''
  label: string = ''
  constructor(icon: string, label: string) { this.icon = icon; this.label = label }
}

@Component export struct VvCommunityBottomTabs {
  @Prop items: VvBottomTabItem[] = [new VvBottomTabItem('⌂','首页'), new VvBottomTabItem('★','热点'),
    new VvBottomTabItem('●','消息'), new VvBottomTabItem('♟','我的')]
  @Prop selectedIndex: number = 1
  onChange: (index: number) => void = () => {}
  build() { Column() { Divider().color('#162751').strokeWidth(4); Row() { ForEach(this.items,
    (item: VvBottomTabItem, index: number) => { Column() { Text(item.icon).fontSize(22)
      .fontColor(index === this.selectedIndex ? '#1265DE' : '#8E9297'); Text(item.label).fontSize(10)
      .fontColor(index === this.selectedIndex ? '#1265DE' : '#666666') }.layoutWeight(1).onClick(() => this.onChange(index)) }) }
    .width('100%').height(58) }.width('100%').backgroundColor('#F7F8FA') }
}

@Component export struct VvStepGoalDialog {
  @Prop title: ResourceStr = '步数'
  @Prop placeholder: ResourceStr = '请输入目标步数'
  @State value: string = ''
  onCancel: () => void = () => {}
  onConfirm: (value: string) => void = () => {}
  build() { Column() { Text(this.title).fontSize(17).fontWeight(600).width('100%'); TextInput({ text: this.value,
    placeholder: this.placeholder }).type(InputType.Number).height(54).backgroundColor(Color.White)
    .onChange((value: string) => { this.value = value }); Divider().color('#ECECEC'); Row() { Text('取消').layoutWeight(1)
      .height(48).textAlign(TextAlign.Center).fontColor('#BB6D22').onClick(this.onCancel); Divider().vertical(true).height(30)
      .color('#ECECEC'); Text('确定').layoutWeight(1).height(48).textAlign(TextAlign.Center).fontColor('#BB6D22')
      .onClick(() => this.onConfirm(this.value)) }.width('100%') }.width('100%').padding({ left: 14, right: 14, top: 14 })
    .backgroundColor(Color.White).borderRadius(28) }
}

@Component export struct VvMineProfileHeader {
  @Prop avatar: ResourceStr = ''
  @Prop name: ResourceStr = '李先生'
  @Prop email: ResourceStr = '2000000@shenhua.cc'
  onPress: () => void = () => {}
  build() { Row() { if (this.avatar !== '') { Image(this.avatar).width(50).height(50).borderRadius(25) }
    else { Stack() { Circle().width(50).height(50).fill('#DCE4F3'); Text('♙').fontSize(30).fontColor('#AAB8D0') } }
    Column() { Text(this.name).fontSize(16); Text(this.email).fontSize(10).margin({ top: 4 }) }.margin({ left: 10 })
      .alignItems(HorizontalAlign.Start) }.width('100%').height(82).padding({ left: 16 }).backgroundColor(Color.White)
    .borderRadius(18).onClick(this.onPress) }
}

@Component export struct VvMineSettingItem {
  @Prop iconText: ResourceStr = '◉'
  @Prop title: ResourceStr = '推送通知'
  @Prop toggleMode: boolean = true
  @Prop switchEnabled: boolean = false
  onPress: () => void = () => {}
  onToggle: (value: boolean) => void = () => {}
  build() { Row() { Text(this.iconText).fontSize(18).fontColor('#44A8C2'); Text(this.title).fontSize(14).layoutWeight(1)
    .margin({ left: 10 }); if (this.toggleMode) { Toggle({ type: ToggleType.Switch, isOn: this.switchEnabled }).onChange(this.onToggle) }
    else { Text('›').fontSize(25).fontColor('#A0A0A0') } }.width('100%').height(52).padding({ left: 14, right: 14 })
    .backgroundColor(Color.White).borderWidth({ bottom: 1 }).borderColor('#ECECEC').onClick(this.onPress) }
}

@Component export struct VvPublicFilesPanel {
  @Prop heroImage: ResourceStr = ''
  @Prop selectedImage: ResourceStr = ''
  @State content: string = ''
  onSaveImage: () => void = () => {}
  onPickImage: () => void = () => {}
  onSaveText: (value: string) => void = () => {}
  build() { Column({ space: 10 }) {
    Column() { if (this.heroImage !== '') { Image(this.heroImage).width('100%').height(125).objectFit(ImageFit.Cover)
      .borderRadius(18) } else { Column() { Text('PUBLIC IMAGE').fontColor(Color.White) }.width('100%').height(125)
      .backgroundColor('#1595CF').borderRadius(18).justifyContent(FlexAlign.Center) }
      Button('⇩ 保存图片').height(32).fontSize(12).margin({ top: 8 }).onClick(this.onSaveImage) }.width('100%').padding(10)
      .backgroundColor(Color.White).borderRadius(20)
    Column() { Text('从图库中选择一张图片展示').fontSize(13).width('100%'); if (this.selectedImage !== '') {
      Image(this.selectedImage).height(120).width('100%').objectFit(ImageFit.Cover).borderRadius(16).margin({ top: 8 })
    } else { Column() { Text('▱+').fontSize(24).fontColor('#777777') }.height(120).width('100%').backgroundColor('#F1F2F4')
      .borderRadius(16).justifyContent(FlexAlign.Center).margin({ top: 8 }).onClick(this.onPickImage) } }.width('100%')
      .padding(10).backgroundColor(Color.White).borderRadius(20)
    Column() { TextArea({ text: this.content, placeholder: '文件内容…' }).height(90).width('100%').backgroundColor('#F6F7F8')
      .onChange((value: string) => { this.content = value }); Button('保存文本至用户目录').height(38).width('100%')
      .margin({ top: 8 }).onClick(() => this.onSaveText(this.content)) }.width('100%').padding(10).backgroundColor(Color.White)
      .borderRadius(20)
  }.width('100%') }
}

@Component export struct VvZoomableImage {
  @Prop image: ResourceStr = ''
  @Prop backgroundColorValue: ResourceColor = Color.Black
  @State scaleValue: number = 1
  @State offsetX: number = 0
  @State offsetY: number = 0
  onOverlayToggle: () => void = () => {}
  build() { Stack() { if (this.image !== '') { Image(this.image).width('100%').height('100%').objectFit(ImageFit.Contain)
    .scale({ x: this.scaleValue, y: this.scaleValue }).translate({ x: this.offsetX, y: this.offsetY }) }
    else { Column() { Text('IMAGE').fontSize(26).fontColor(Color.White) }.width('100%').height('100%')
      .backgroundColor('#738B7C').justifyContent(FlexAlign.Center).scale({ x: this.scaleValue, y: this.scaleValue }) }
  }.width('100%').height(190).backgroundColor(this.backgroundColorValue).clip(true).onClick(this.onOverlayToggle)
    .gesture(PinchGesture().onActionUpdate((event: GestureEvent) => { this.scaleValue = Math.max(1, Math.min(3, event.scale)) })) }
}

@Component export struct VvShortVideoActionRail {
  @Prop avatar: ResourceStr = ''
  @Prop liked: boolean = false
  @Prop likes: number = 0
  @Prop comments: number = 102
  @Prop shares: number = 0
  onLike: () => void = () => {}
  onComment: () => void = () => {}
  onShare: () => void = () => {}
  build() { Column({ space: 5 }) { if (this.avatar !== '') { Image(this.avatar).width(44).height(44).borderRadius(22)
    .borderWidth(2).borderColor(Color.White) } else { Circle().width(44).height(44).fill('#725AB6').stroke(Color.White).strokeWidth(2) }
    Text(this.liked ? '♥' : '♡').fontSize(31).fontColor(this.liked ? '#F14962' : Color.White).onClick(this.onLike)
    Text(this.likes === 0 ? 'Like' : `${this.likes}`).fontSize(10).fontColor(Color.White)
    Text('▣').fontSize(28).fontColor(Color.White).onClick(this.onComment); Text(`${this.comments}`).fontSize(10).fontColor(Color.White)
    Text('↗').fontSize(28).fontColor(Color.White).onClick(this.onShare); Text(this.shares === 0 ? 'Share' : `${this.shares}`)
      .fontSize(10).fontColor(Color.White) }.width(58).padding({ top: 8, bottom: 8 }).backgroundColor('#30000000') }
}

@Component export struct VvCampusImageStack {
  @Prop images: ResourceStr[] = []
  @Prop activeIndex: number = 1
  onChange: (index: number) => void = () => {}
  onPreview: (index: number) => void = () => {}
  build() { Stack({ alignContent: Alignment.Center }) { ForEach([-2, -1, 0, 1, 2], (delta: number) => {
    Stack() { if (this.images.length > 0) { Image(this.images[(this.activeIndex + delta + this.images.length) % this.images.length])
      .width(210 - Math.abs(delta) * 24).height(190 - Math.abs(delta) * 22).objectFit(ImageFit.Cover).borderRadius(12) }
      else { Column() { Text(delta === 0 ? 'CAMPUS' : 'SCENE').fontColor(Color.White) }.width(210 - Math.abs(delta) * 24)
        .height(190 - Math.abs(delta) * 22).backgroundColor(delta === 0 ? '#6D9FB2' : '#9EB4B8').borderRadius(12)
        .justifyContent(FlexAlign.Center) } }.offset({ x: delta * 44 }).opacity(1 - Math.abs(delta) * 0.18)
      .blur(Math.abs(delta) * 2).zIndex(3 - Math.abs(delta)).onClick(() => delta === 0 ? this.onPreview(this.activeIndex) :
        this.onChange(this.activeIndex + delta)) }) }.width('100%').height(210) }
}

@Component export struct VvImageAdjustmentTabs {
  @Prop labels: string[] = ['亮度', '透明度', '饱和度']
  @Prop values: number[] = [51, 80, 68]
  @Prop selectedIndex: number = 0
  onSelect: (index: number) => void = () => {}
  onValueChange: (index: number, value: number) => void = () => {}
  build() { Column() { Text(`${this.values[this.selectedIndex]}`).fontSize(12).fontColor(Color.White)
    Slider({ value: this.values[this.selectedIndex], min: 0, max: 100 }).width('80%').trackColor(Color.White)
      .selectedColor('#087EFA').blockColor('#DADCE0').onChange((value: number) => this.onValueChange(this.selectedIndex, value))
    Row() { ForEach(this.labels, (label: string, index: number) => { Column() { Text(['◉','◒','◌'][index]).fontSize(22)
      .fontColor(index === this.selectedIndex ? '#087EFA' : Color.White); Text(label).fontSize(10)
      .fontColor(index === this.selectedIndex ? '#087EFA' : Color.White).margin({ top: 4 }) }.layoutWeight(1)
      .onClick(() => this.onSelect(index)) }) }.width('100%').margin({ top: 12 })
  }.width('100%').padding({ top: 12, bottom: 12 }).backgroundColor(Color.Black) }
}

export class VvHealthTaskItem {
  iconText: string = ''
  name: string = ''
  value: string = ''
  done: boolean = false
  constructor(iconText: string, name: string, value: string, done: boolean = false) {
    this.iconText = iconText; this.name = name; this.value = value; this.done = done
  }
}

@Component export struct VvHealthTaskList {
  @Prop title: ResourceStr = '任务列表'
  @Prop tasks: VvHealthTaskItem[] = [new VvHealthTaskItem('◷','早起','已完成',true),
    new VvHealthTaskItem('▰','喝水','-- / 1 L'), new VvHealthTaskItem('●','吃苹果','-- / 1 个'),
    new VvHealthTaskItem('☺','每日微笑','-- / 1 次')]
  onTask: (index: number) => void = () => {}
  build() { Column({ space: 10 }) { Text(this.title).fontSize(22).fontWeight(600).width('100%'); ForEach(this.tasks,
    (task: VvHealthTaskItem, index: number) => { Row() { Text(task.iconText).fontSize(28).fontColor(['#F9AF24','#48B7E8',
      '#F26D66','#57D0A3'][index % 4]); Text(task.name).fontSize(17).margin({ left: 10 }).layoutWeight(1); Text(task.value)
      .fontSize(15) }.width('100%').height(64).padding({ left: 14, right: 14 }).backgroundColor(Color.White).borderRadius(17)
      .onClick(() => this.onTask(index)) }) }.width('100%').padding(10).backgroundColor('#F3F4F5') }
}

@Component export struct VvHealthTaskTemplatePicker {
  @Prop tasks: VvHealthTaskItem[] = [new VvHealthTaskItem('◷','早起',''), new VvHealthTaskItem('▰','喝水',''),
    new VvHealthTaskItem('●','吃苹果',''), new VvHealthTaskItem('☺','每日微笑',''), new VvHealthTaskItem('♨','每日刷牙','')]
  @Prop openedIndex: number = -1
  onSelect: (index: number) => void = () => {}
  build() { Column({ space: 10 }) { ForEach(this.tasks, (task: VvHealthTaskItem, index: number) => { Row() {
    Text(task.iconText).fontSize(24).fontColor(['#F9AF24','#48B7E8','#F26D66','#57D0A3','#8B65E8'][index % 5])
    Text(task.name).fontSize(17).margin({ left: 10 }).layoutWeight(1)
    if (index === this.openedIndex) { Text('已开启').fontSize(13).margin({ right: 8 }) }
    Text('›').fontSize(27).fontColor('#777777') }.width('100%').height(62)
    .padding({ left: 14, right: 14 }).backgroundColor(Color.White).borderRadius(17).onClick(() => this.onSelect(index)) }) }
    .width('100%').padding(10).backgroundColor('#F3F4F5') }
}

@Component export struct VvHealthTargetTimePicker {
  @Prop title: ResourceStr = '目标设置'
  @Prop selectedHour: number = 8
  @Prop selectedMinute: number = 0
  onCancel: () => void = () => {}
  onConfirm: (hour: number, minute: number) => void = () => {}
  build() { Column() { Text(this.title).fontSize(21).fontWeight(600).margin({ top: 10, bottom: 12 }); TimePicker({ selected:
    new Date(2026, 0, 1, this.selectedHour, this.selectedMinute), format: TimePickerFormat.HOUR_MINUTE }).useMilitaryTime(true)
    .height(170); Row() { Text('取消').fontSize(18).fontColor('#1769FF').onClick(this.onCancel); Text('确定').fontSize(18)
      .fontColor('#1769FF').onClick(() => this.onConfirm(this.selectedHour, this.selectedMinute)) }.width('100%').height(52)
      .justifyContent(FlexAlign.SpaceAround) }.width('100%').padding(12).backgroundColor(Color.White).borderRadius(28) }
}
