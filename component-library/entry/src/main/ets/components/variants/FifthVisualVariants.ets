/* Batch 05: source-specific visual variants. App-owned state/services are exposed as props and callbacks. */

export class VvBreadcrumbItem {
  label: string = ''
  leadingText: string = ''
  constructor(label: string, leadingText: string = '') {
    this.label = label
    this.leadingText = leadingText
  }
}

@Component
export struct VvPieBreadcrumb {
  @Prop items: VvBreadcrumbItem[] = [new VvBreadcrumbItem('pieDesign'), new VvBreadcrumbItem('entry'),
    new VvBreadcrumbItem('src'), new VvBreadcrumbItem('main'), new VvBreadcrumbItem('ets')]
  @Prop fontSizeValue: number = 14
  @Prop textColor: ResourceColor = '#242424'
  @Prop backgroundColorValue: ResourceColor = Color.White
  onItemClick: (index: number) => void = () => {}
  build() {
    Row() {
      ForEach(this.items, (item: VvBreadcrumbItem, index: number) => {
        Row() {
          if (item.leadingText !== '') { Text(item.leadingText).fontSize(this.fontSizeValue).margin({ right: 3 }) }
          Text(item.label).fontSize(this.fontSizeValue).fontColor(this.textColor).maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
          if (index < this.items.length - 1) { Text('›').fontSize(this.fontSizeValue + 2).fontColor('#777777')
            .margin({ left: 4, right: 4 }) }
        }.onClick(() => this.onItemClick(index))
      })
    }.height(32).width('100%').padding({ left: 8, right: 8 }).backgroundColor(this.backgroundColorValue)
  }
}

@Component
export struct VvScanPickerDialog {
  @Prop primaryTab: ResourceStr = '所有图片'
  @Prop secondaryTab: ResourceStr = '所有相册'
  @Prop noticeTitle: ResourceStr = '安全访问图库'
  @Prop noticeText: ResourceStr = '应用仅可访问您选定的图片和视频，无法访问图库其他内容。'
  @Prop actionText: ResourceStr = '进一步了解'
  @Prop confirmText: ResourceStr = '知道了'
  onClose: () => void = () => {}
  onConfirm: () => void = () => {}
  build() {
    Column() {
      Row() {
        Row() {
          Text(this.primaryTab).fontSize(12).fontWeight(500).width(88).height(30).textAlign(TextAlign.Center)
            .backgroundColor(Color.White).borderRadius(16)
          Text(this.secondaryTab).fontSize(12).fontColor('#555555').width(88).textAlign(TextAlign.Center)
        }.height(32).backgroundColor('#E5E6EA').borderRadius(17)
        Button('×').width(34).height(34).borderRadius(17).backgroundColor('#E5E6EA').fontColor('#242424')
          .fontSize(20).onClick(this.onClose)
      }.width('100%').justifyContent(FlexAlign.SpaceBetween)
      Row() { Text('⌕').fontSize(18).fontColor('#777777'); Text('照片、人物、地点…').fontSize(13)
        .fontColor('#777777').margin({ left: 6 }) }.height(36).width('100%').padding({ left: 12 })
        .backgroundColor('#E5E6EA').borderRadius(18).margin({ top: 10 })
      Column() {
        Row() { Column() { Text('▣').fontSize(18).fontColor('#1777E5') }.width(26).height(26).borderRadius(7)
          .backgroundColor(Color.White).justifyContent(FlexAlign.Center)
          Column() { Text(this.noticeTitle).fontSize(13).fontWeight(500); Text(this.noticeText).fontSize(10)
            .fontColor('#555555').maxLines(2); Text(this.actionText).fontSize(10).fontColor('#1677D2') }
            .layoutWeight(1).alignItems(HorizontalAlign.Start).margin({ left: 8 })
          Text('×').fontColor('#666666').fontSize(17).alignSelf(ItemAlign.Start)
        }.width('100%')
      }.width('100%').padding(10).backgroundColor('#E5E6EA').borderRadius(12).margin({ top: 10 })
      Row({ space: 8 }) {
        Column() { Text('▣').fontSize(22); Text('拍照').fontSize(11).fontColor('#555555') }.width(54).height(70)
          .justifyContent(FlexAlign.Center)
        Column() { Text('QR').fontSize(16).fontWeight(600) }.width(72).height(72).backgroundColor('#CED0D4')
          .justifyContent(FlexAlign.Center)
        Column() { Text('▦').fontSize(25) }.width(72).height(72).backgroundColor('#D7D8DB')
          .justifyContent(FlexAlign.Center)
      }.width('100%').margin({ top: 8 })
      Button(this.confirmText).width('100%').height(38).margin({ top: 10 }).onClick(this.onConfirm)
    }.width('100%').padding(12).backgroundColor('#F0F1F4').borderRadius(22)
  }
}

@Component
export struct VvMusicControlArea {
  @Prop currentTime: ResourceStr = '01:24'
  @Prop totalTime: ResourceStr = '03:58'
  @Prop progress: number = 35
  @Prop playing: boolean = false
  onProgressChange: (value: number) => void = () => {}
  onPrevious: () => void = () => {}
  onPlayPause: () => void = () => {}
  onNext: () => void = () => {}
  onAction: (index: number) => void = () => {}
  build() {
    Column() {
      Row() {
        ForEach(['♡', '⇩', '•••', '⌘'], (icon: string, index: number) => {
          Column() { Text(icon).fontSize(24).fontColor('#476185'); Text(['收藏', '下载', '评论', '分享'][index])
            .fontSize(11).fontColor('#476185').margin({ top: 2 }) }.onClick(() => this.onAction(index))
        })
      }.width('100%').justifyContent(FlexAlign.SpaceBetween)
      Slider({ min: 0, max: 100, value: this.progress }).height(24).selectedColor('#476185').trackColor('#C9D4E4')
        .blockColor(Color.White).onChange((value: number) => this.onProgressChange(value))
      Row() { Text(this.currentTime).fontSize(10).fontColor('#476185'); Text(this.totalTime).fontSize(10)
        .fontColor('#476185') }.width('100%').justifyContent(FlexAlign.SpaceBetween)
      Row() {
        Button() { Image($r('app.media.vv_music_previous')).width(28).height(28) }.width(44).height(44).borderRadius(22)
          .backgroundColor(Color.Transparent).onClick(this.onPrevious)
        Button() { Image(this.playing ? $r('app.media.vv_music_pause') : $r('app.media.vv_music_play')).width(30).height(30) }
          .width(58).height(58).borderRadius(29).backgroundColor('#476185').onClick(this.onPlayPause)
        Button() { Image($r('app.media.vv_music_next')).width(28).height(28) }.width(44).height(44).borderRadius(22)
          .backgroundColor(Color.Transparent).onClick(this.onNext)
      }.width('100%').justifyContent(FlexAlign.SpaceAround).margin({ top: 6 })
    }.width('100%').padding(14).backgroundColor('#EAF1FA').borderRadius(16)
  }
}

export class VvSongItem {
  title: string = ''
  singer: string = ''
  badge: string = ''
  constructor(title: string, singer: string, badge: string = 'VIP') {
    this.title = title
    this.singer = singer
    this.badge = badge
  }
}

@Component
export struct VvMusicPlayList {
  @Prop songs: VvSongItem[] = [new VvSongItem('Dream It Possible', 'Delacey'),
    new VvSongItem('不知道', '张三-你好我好都好', 'SQ'), new VvSongItem('还是歌名', '不知道你是谁')]
  onPlayAll: () => void = () => {}
  onSongClick: (index: number) => void = () => {}
  onMore: (index: number) => void = () => {}
  build() {
    Column() {
      Row() { Image($r('app.media.vv_playlist_play_all')).width(22).height(22); Text(`播放全部(${this.songs.length})`).fontSize(15)
        .fontWeight(500).margin({ left: 8 }); Blank(); Image($r('app.media.vv_playlist_order')).width(20).height(20);
        Image($r('app.media.vv_playlist_sort')).width(20).height(20).margin({ left: 16 }) }
        .height(48).width('100%').padding({ left: 12, right: 12 }).onClick(this.onPlayAll)
      ForEach(this.songs, (song: VvSongItem, index: number) => {
        Row() {
          Column() { Text(song.title).fontSize(14).fontColor('#202020'); Row() {
            Text(song.badge).fontSize(7).fontColor('#ED3B57').borderWidth(1).borderColor('#ED3B57').borderRadius(2)
              .padding({ left: 2, right: 2 }); Text(song.singer).fontSize(9).fontColor('#929292').margin({ left: 5 }) }
          }.layoutWeight(1).alignItems(HorizontalAlign.Start).justifyContent(FlexAlign.Center)
          Button() { Image($r('app.media.vv_playlist_more')).width(20).height(20) }.width(34).height(42)
            .backgroundColor(Color.Transparent).onClick(() => this.onMore(index))
        }.height(55).width('100%').padding({ left: 12, right: 4 }).borderWidth({ bottom: 1 })
          .borderColor('#EEEEEE').onClick(() => this.onSongClick(index))
      })
    }.width('100%').backgroundColor(Color.White).borderRadius(14)
  }
}
export class VvShortcutItem {
  iconText: string = ''
  label: string = ''
  constructor(iconText: string, label: string) { this.iconText = iconText; this.label = label }
}

@Component
export struct VvVideoShortcutStrip {
  @Prop items: VvShortcutItem[] = [new VvShortcutItem('▦', '全部'), new VvShortcutItem('▥', '周热榜'),
    new VvShortcutItem('◆', '免费'), new VvShortcutItem('★', '经典'), new VvShortcutItem('▶', '短片')]
  @Prop selectedIndex: number = 0
  onSelect: (index: number) => void = () => {}
  build() {
    List({ space: 18 }) {
      ForEach(this.items, (item: VvShortcutItem, index: number) => { ListItem() { Column() {
        Column() { Text(item.iconText).fontSize(19).fontColor('#F47B43') }.width(34).height(34).borderRadius(17)
          .backgroundColor('#FFF0E8').justifyContent(FlexAlign.Center)
        Text(item.label).fontSize(10).fontColor(this.selectedIndex === index ? '#F47B43' : '#202020').margin({ top: 3 })
      }.width(44).onClick(() => this.onSelect(index)) } })
    }.listDirection(Axis.Horizontal).scrollBar(BarState.Off).edgeEffect(EdgeEffect.None).width('100%')
  }
}

@Component
export struct VvNewsCard {
  @Prop badge: ResourceStr = '新闻'
  @Prop title: ResourceStr = '入春来，百花香'
  @Prop content: ResourceStr = '随着气温升高，连日来，某某县某街道的各个角度盛开了各种各样的花朵，让人眼花缭乱……'
  @Prop source: ResourceStr = '2022年08月16日'
  @Prop images: ResourceStr[] = []
  onPress: () => void = () => {}
  build() {
    Column() {
      Row() { Text(this.badge).fontSize(10).fontColor('#1777E5').borderWidth(1).borderColor('#1777E5')
        .borderRadius(3).padding({ left: 3, right: 3 }); Text(this.title).fontSize(15).fontWeight(600).margin({ left: 7 }) }
      Text(this.content).fontSize(12).lineHeight(18).maxLines(3).textOverflow({ overflow: TextOverflow.Ellipsis })
        .margin({ top: 6 }).width('100%')
      Row({ space: 4 }) {
        ForEach([0, 1, 2], (index: number) => {
          if (index < this.images.length && this.images[index] !== '') { Image(this.images[index]).height(62).layoutWeight(1)
            .objectFit(ImageFit.Cover).borderRadius(5) }
          else { Column() { Text(['花', '春', '景'][index]).fontSize(20).fontColor(Color.White) }.height(62).layoutWeight(1)
            .backgroundColor(['#E8B846', '#B45339', '#D5A5A0'][index]).borderRadius(5).justifyContent(FlexAlign.Center) }
        })
      }.width('100%').margin({ top: 7 })
      Text(this.source).fontSize(10).fontColor('#999999').margin({ top: 5 })
    }.width('100%').padding(10).backgroundColor(Color.White).borderRadius(12).alignItems(HorizontalAlign.Start)
      .onClick(this.onPress)
  }
}

@Component
export struct VvPedometerCompletion {
  @Prop progress: number = 36
  @Prop targetText: ResourceStr = '设置目标'
  onSetTarget: () => void = () => {}
  build() {
    Stack({ alignContent: Alignment.Center }) {
      Column() {
        Progress({ value: this.progress, total: 100, type: ProgressType.Ring }).width(118).height(118).color(Color.White)
          .style({ strokeWidth: 10, scaleCount: 0, scaleWidth: 0 })
        Button(this.targetText).width(82).height(30).borderRadius(15).backgroundColor(Color.White).fontColor('#383838')
          .fontSize(12).margin({ top: 12 }).onClick(this.onSetTarget)
      }.width('100%').height(208).justifyContent(FlexAlign.Center)
      Row() { Text(`${this.progress}`).fontSize(30).fontWeight(600).fontColor(Color.White); Text('%').fontSize(14)
        .fontColor(Color.White).margin({ top: 11 }) }.margin({ bottom: 42 })
    }.width('100%').height(208).backgroundColor('#FF7A0B').borderRadius(12)
  }
}

@Component
export struct VvLoginBrandHeader {
  @Prop logo: ResourceStr = ''
  @Prop title: ResourceStr = '登录界面'
  @Prop subtitle: ResourceStr = '登录账号以使用更多服务'
  build() {
    Column() {
      if (this.logo !== '') { Image(this.logo).width(62).height(62).borderRadius(14) }
      else { Grid() { ForEach([0, 1, 2, 3], () => { GridItem() { Circle().width(15).height(15).fill(Color.White) } }) }
        .columnsTemplate('1fr 1fr').rowsTemplate('1fr 1fr').width(62).height(62).padding(10).backgroundColor('#1677FF')
        .borderRadius(14) }
      Text(this.title).fontSize(19).fontWeight(500).fontColor('#252932').margin({ top: 9 })
      Text(this.subtitle).fontSize(12).fontColor('#9A9DA5').margin({ top: 4 })
    }.width('100%').height(150).justifyContent(FlexAlign.Center).backgroundColor('#F4F5F7')
  }
}

@Component
export struct VvLoginFormPanel {
  @Prop accountPlaceholder: ResourceStr = '账号'
  @Prop passwordPlaceholder: ResourceStr = '密码'
  @Prop loginText: ResourceStr = '登录'
  @State account: string = ''
  @State password: string = ''
  onAccountChange: (value: string) => void = () => {}
  onPasswordChange: (value: string) => void = () => {}
  onLogin: (account: string, password: string) => void = () => {}
  onMessageLogin: () => void = () => {}
  onForgot: () => void = () => {}
  onRegister: () => void = () => {}
  build() {
    Column() {
      Column() {
        TextInput({ text: this.account, placeholder: this.accountPlaceholder }).height(48).backgroundColor(Color.White)
          .padding({ left: 14 }).onChange((value: string) => { this.account = value; this.onAccountChange(value) })
        Divider().color('#ECEDEF').margin({ left: 14, right: 14 })
        TextInput({ text: this.password, placeholder: this.passwordPlaceholder }).height(48).type(InputType.Password)
          .backgroundColor(Color.White).padding({ left: 14 })
          .onChange((value: string) => { this.password = value; this.onPasswordChange(value) })
      }.borderRadius(16).clip(true)
      Row() { Text('短信验证码登录').fontSize(11).fontColor('#0989DC').onClick(this.onMessageLogin); Blank()
        Text('忘记密码').fontSize(11).fontColor('#0989DC').onClick(this.onForgot) }.width('100%').margin({ top: 8 })
      Button(this.loginText).width('100%').height(40).borderRadius(20).backgroundColor('#087EFA').fontSize(14)
        .margin({ top: 48 }).onClick(() => this.onLogin(this.account, this.password))
      Text('注册账号').fontSize(12).fontColor('#0989DC').margin({ top: 10 }).onClick(this.onRegister)
    }.width('100%').padding(2).backgroundColor('#F4F5F7')
  }
}

@Component
export struct VvMediaBanner {
  @Prop image: ResourceStr = ''
  @Prop category: ResourceStr = 'Classic Films'
  @Prop title: ResourceStr = '大山深处'
  @Prop activeIndex: number = 0
  onPress: () => void = () => {}
  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      if (this.image !== '') { Image(this.image).width('100%').height(150).objectFit(ImageFit.Cover).borderRadius(12) }
      else { Column() { Text('山水电影').fontSize(24).fontColor(Color.White).fontWeight(600) }.width('100%').height(150)
        .justifyContent(FlexAlign.Center).backgroundColor('#65A5C7').borderRadius(12) }
      Column() { Text(this.category).fontSize(12).fontColor(Color.White).opacity(0.72); Text(this.title).fontSize(21)
        .fontWeight(600).fontColor(Color.White).margin({ top: 5 }) }.margin({ left: 18, top: 18 })
      Row({ space: 5 }) { ForEach([0, 1, 2, 3], (index: number) => { Circle().width(index === this.activeIndex ? 8 : 5)
        .height(index === this.activeIndex ? 8 : 5).fill(index === this.activeIndex ? Color.White : '#99FFFFFF') }) }
        .align(Alignment.Bottom).margin({ bottom: 9 })
    }.width('100%').height(150).onClick(this.onPress)
  }
}

@Component
export struct VvCampusBuildingInfo {
  @Prop dividerImage: ResourceStr = ''
  @Prop buildingImage: ResourceStr = ''
  @Prop description: ResourceStr = '校园建筑坐落于湖畔，保留原组件由星线、介绍文字和圆角大图组成的层级。'
  build() {
    Column() {
      if (this.dividerImage !== '') { Image(this.dividerImage).width('90%').height(18).objectFit(ImageFit.Fill) }
      else { Row() { Divider().layoutWeight(1).color('#E7B65D'); Text('✦').fontColor('#E7B65D').margin({ left: 6, right: 6 });
        Divider().layoutWeight(1).color('#E7B65D') }.width('90%') }
      Text(this.description).fontSize(14).lineHeight(21).width('90%').margin({ top: 12 })
      if (this.buildingImage !== '') { Image(this.buildingImage).width('90%').height(150).objectFit(ImageFit.Cover)
        .borderRadius(14).margin({ top: 12 }) }
      else { Column() { Text('CAMPUS').fontSize(24).fontColor(Color.White).fontWeight(600) }.width('90%').height(150)
        .justifyContent(FlexAlign.Center).backgroundColor('#6B8B77').borderRadius(14).margin({ top: 12 }) }
    }.width('100%').alignItems(HorizontalAlign.Center)
  }
}

export class VvAchievementItem {
  days: number = 0
  unlocked: boolean = false
  constructor(days: number, unlocked: boolean = false) { this.days = days; this.unlocked = unlocked }
}

@Component
export struct VvAchievementGrid {
  @Prop title: ResourceStr = '我的成就'
  @Prop items: VvAchievementItem[] = [new VvAchievementItem(3, true), new VvAchievementItem(7, true),
    new VvAchievementItem(30), new VvAchievementItem(50), new VvAchievementItem(73), new VvAchievementItem(99)]
  onBack: () => void = () => {}
  onSelect: (index: number) => void = () => {}
  build() {
    Column() {
      Row() { Button('‹').width(36).height(36).backgroundColor(Color.Transparent).fontColor(Color.White).fontSize(28)
        .onClick(this.onBack); Text(this.title).fontSize(20).fontWeight(600).fontColor(Color.White).layoutWeight(1) }
        .width('100%').height(48)
      Flex({ direction: FlexDirection.Row, wrap: FlexWrap.Wrap }) {
        ForEach(this.items, (item: VvAchievementItem, index: number) => {
          Column() {
            Stack() { Polygon({ width: 76, height: 76 }).points([[38, 2], [70, 20], [70, 56], [38, 74], [6, 56], [6, 20]])
              .fill(Color.Transparent).stroke(item.unlocked ? '#E2B24F' : '#3B3B3F').strokeWidth(4)
              Column() { Text(`${item.days}`).fontSize(26).fontWeight(700).fontColor(item.unlocked ? '#E2B24F' : '#323236');
                Text('DAY').fontSize(8).fontColor(item.unlocked ? '#E2B24F' : '#323236') }.justifyContent(FlexAlign.Center) }
            Text(`连续${item.days}天达成`).fontSize(11).fontColor(Color.White).margin({ top: 10 })
          }.width('33%').height(126).justifyContent(FlexAlign.Center).onClick(() => this.onSelect(index))
        })
      }.width('100%')
    }.width('100%').padding(12).backgroundColor(Color.Black)
  }
}
