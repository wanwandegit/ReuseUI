/* Final union batch: independent upstream structures not covered by batches 01-07. */

@Component export struct VvCampusImageDialog {
  @Prop images: ResourceStr[] = []
  @Prop currentIndex: number = 0
  onClose: () => void = () => {}
  onChange: (index: number) => void = () => {}
  build() {
    Stack({ alignContent: Alignment.Center }) {
      if (this.images.length > 0) {
        Image(this.images[this.currentIndex % this.images.length]).width('100%').height(230)
          .objectFit(ImageFit.Contain)
      } else {
        Column() { Text('CAMPUS PHOTO').fontSize(20).fontColor(Color.White) }.width('100%').height(230)
          .backgroundColor('#486777').justifyContent(FlexAlign.Center)
      }
      Row() {
        Button('<').width(38).height(38).backgroundColor('#66000000').onClick(() => this.onChange(this.currentIndex - 1))
        Blank()
        Button('X').width(38).height(38).backgroundColor('#66000000').onClick(this.onClose)
        Button('>').width(38).height(38).backgroundColor('#66000000').onClick(() => this.onChange(this.currentIndex + 1))
      }.width('100%').padding(10).alignItems(VerticalAlign.Top)
      Text(`${this.currentIndex + 1} / ${Math.max(1, this.images.length)}`).fontSize(11).fontColor(Color.White)
        .padding({ left: 10, right: 10, top: 4, bottom: 4 }).backgroundColor('#77000000').borderRadius(12)
        .position({ x: 118, y: 200 })
    }.width('100%').height(250).backgroundColor(Color.Black).borderRadius(16).clip(true)
  }
}

export class VvCampusPosition {
  iconText: string = ''
  label: string = ''
  constructor(iconText: string, label: string) { this.iconText = iconText; this.label = label }
}

@Component export struct VvCampusMapPanel {
  @Prop positions: VvCampusPosition[] = [new VvCampusPosition('A', 'Academic'), new VvCampusPosition('L', 'Library'),
    new VvCampusPosition('S', 'Stadium')]
  @Prop expanded: boolean = true
  onToggle: () => void = () => {}
  onSelect: (index: number) => void = () => {}
  build() {
    Column() {
      Column() { Image(this.expanded ? $r('app.media.vv_campus_panel_down') : $r('app.media.vv_campus_panel_up'))
        .width(22).height(12) }.width('100%').height(28).justifyContent(FlexAlign.Center).onClick(this.onToggle)
      if (this.expanded) {
        Row() { ForEach(this.positions, (item: VvCampusPosition, index: number) => {
          Column({ space: 6 }) { Stack() { Circle().width(42).height(42).fill(index === 0 ? '#1988EF' : '#EEF1F4')
            Text(item.iconText).fontSize(14).fontWeight(700).fontColor(index === 0 ? Color.White : '#687280') }
            Text(item.label).fontSize(10).fontColor('#4F5965') }.layoutWeight(1).onClick(() => this.onSelect(index))
        }) }.width('100%').height(76)
      }
    }.width('100%').padding({ left: 10, right: 10, bottom: 8 }).backgroundColor(Color.White)
      .borderRadius({ topLeft: 22, topRight: 22 }).shadow({ radius: 14, color: '#24000000', offsetY: -3 })
  }
}

@Component export struct VvCampusSwiperCard {
  @Prop images: ResourceStr[] = []
  @Prop title: ResourceStr = 'Innovation Center'
  @Prop description: ResourceStr = 'A landmark building with public learning spaces.'
  @Prop selectedIndex: number = 0
  onChange: (index: number) => void = () => {}
  onExpand: () => void = () => {}
  build() {
    Column() {
      Stack({ alignContent: Alignment.Bottom }) {
        if (this.images.length > 0) { Image(this.images[this.selectedIndex % this.images.length]).width('100%').height(130)
          .objectFit(ImageFit.Cover).borderRadius(14) }
        else { Column() { Text('CAMPUS').fontSize(20).fontColor(Color.White) }.width('100%').height(130)
          .backgroundColor('#7EA2B5').borderRadius(14).justifyContent(FlexAlign.Center) }
        Row({ space: 5 }) { ForEach([0, 1, 2], (index: number) => { Circle().width(index === this.selectedIndex ? 16 : 6)
          .height(6).fill(index === this.selectedIndex ? Color.White : '#88FFFFFF').onClick(() => this.onChange(index)) }) }
          .margin({ bottom: 8 })
      }.width('100%')
      Row() { Column({ space: 4 }) { Text(this.title).fontSize(17).fontWeight(700); Text(this.description).fontSize(11)
        .fontColor('#79818C').maxLines(2) }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Button() { Image($r('app.media.vv_campus_panel_down')).width(20).height(11) }.width(36).height(36)
          .backgroundColor('#F0F2F5').onClick(this.onExpand) }
        .width('100%').margin({ top: 10 })
    }.width('100%').padding(10).backgroundColor(Color.White).borderRadius(18)
  }
}

export class VvTransitRoute {
  name: string = ''
  status: string = ''
  interval: string = ''
  colorValue: string = '#55A36F'
  constructor(name: string, status: string, interval: string, colorValue: string) {
    this.name = name; this.status = status; this.interval = interval; this.colorValue = colorValue
  }
}

@Component export struct VvCampusTransitRoutes {
  @Prop routes: VvTransitRoute[] = [new VvTransitRoute('Route 1', 'In service', '10 min', '#55A36F'),
    new VvTransitRoute('Route 2', 'Preparing', '17 min', '#E48B36'), new VvTransitRoute('Route 3', 'In service', '37 min', '#4C89C6')]
  onSelect: (index: number) => void = () => {}
  build() {
    Column() {
      Stack({ alignContent: Alignment.Center }) { Image($r('app.media.vv_campus_train_map')).width('100%').height(94)
        .objectFit(ImageFit.Cover).borderRadius(12); Text('CAMPUS SHUTTLE MAP').fontSize(13).fontWeight(700).fontColor(Color.White)
        .backgroundColor('#66000000').padding({ left: 10, right: 10, top: 4, bottom: 4 }).borderRadius(10) }.width('100%').height(94)
      ForEach(this.routes, (route: VvTransitRoute, index: number) => {
        Row() { Circle().width(10).height(10).fill(route.colorValue); Text(route.name).fontSize(14).fontWeight(600)
          .margin({ left: 9 }); Text(` (${route.status})`).fontSize(10).fontColor(route.colorValue); Blank(); Text(route.interval)
          .fontSize(10).fontColor('#838B95'); Text(' >').fontSize(14).fontColor('#A5ABB3') }.width('100%').height(48)
          .borderWidth({ bottom: 1 }).borderColor('#EEF0F3').onClick(() => this.onSelect(index))
      })
    }.width('100%')
  }
}
export class VvCampusZone {
  title: string = ''
  subtitle: string = ''
  colorValue: string = '#9CB9C5'
  constructor(title: string, subtitle: string, colorValue: string) {
    this.title = title; this.subtitle = subtitle; this.colorValue = colorValue
  }
}

@Component export struct VvCampusZoneCarousel {
  @Prop zones: VvCampusZone[] = [new VvCampusZone('Art Zone', 'Gallery and studio', '#D4A794'),
    new VvCampusZone('Science Zone', 'Labs and innovation', '#83AFC2'), new VvCampusZone('Sports Zone', 'Arena and field', '#92B38D')]
  @Prop selectedIndex: number = 0
  onSelect: (index: number) => void = () => {}
  build() {
    Row({ space: 10 }) { ForEach(this.zones, (zone: VvCampusZone, index: number) => {
      Column() { Blank().layoutWeight(1); Text(zone.title).fontSize(15).fontWeight(700).fontColor(Color.White)
        Text(zone.subtitle).fontSize(9).fontColor('#EFFFFFFF').margin({ top: 4 }) }.width(index === this.selectedIndex ? 158 : 112)
        .height(index === this.selectedIndex ? 150 : 126).padding(12).alignItems(HorizontalAlign.Start)
        .backgroundColor(zone.colorValue).borderRadius(16).opacity(index === this.selectedIndex ? 1 : 0.72)
        .onClick(() => this.onSelect(index))
    }) }.width('100%').height(158).alignItems(VerticalAlign.Center)
  }
}

@Component export struct VvLotteryWheel {
  @Prop labels: string[] = ['Cake', 'Burger', 'Candy', 'Fruit', 'Coffee', 'Smile', 'Gift', 'Star']
  @Prop activeIndex: number = 0
  onStart: () => void = () => {}
  build() {
    Stack({ alignContent: Alignment.Center }) {
      Circle().width(242).height(242).fill('#FF9E16').stroke('#FF7B14').strokeWidth(12)
      Circle().width(202).height(202).fill('#FFF0B5').stroke('#FFBF22').strokeWidth(5)
      Column() { ForEach(this.labels.slice(0, 4), (label: string, index: number) => {
        Text(label).fontSize(10).fontWeight(index === this.activeIndex ? 700 : 400)
          .fontColor(index === this.activeIndex ? '#E94E23' : '#A7682E').margin({ top: index === 0 ? 0 : 19 })
      }) }.position({ x: 102, y: 34 })
      Row() { Text(this.labels[6]).fontSize(10).fontColor('#A7682E'); Blank(); Text(this.labels[2]).fontSize(10).fontColor('#A7682E') }
        .width(182)
      Button('START').width(74).height(74).borderRadius(37).fontSize(12).fontColor('#F07A2D').backgroundColor(Color.White)
        .borderWidth(8).borderColor('#FFB11B').onClick(this.onStart)
    }.width('100%').height(258)
  }
}

@Component export struct VvCropRatioSelector {
  @Prop labels: string[] = ['Free', '1:1', '4:3', '16:9']
  @Prop selectedIndex: number = 0
  onSelect: (index: number) => void = () => {}
  build() {
    Row() { ForEach(this.labels, (label: string, index: number) => {
      Column({ space: 6 }) {
        Column().width(index === 3 ? 32 : index === 2 ? 26 : 22).height(index === 1 ? 22 : 18)
          .borderWidth(2).borderColor(index === this.selectedIndex ? '#1680F8' : Color.White)
        Text(label).fontSize(10).fontColor(index === this.selectedIndex ? '#1680F8' : Color.White)
      }.layoutWeight(1).onClick(() => this.onSelect(index))
    }) }.width('100%').height(76).padding({ top: 12, bottom: 10 }).backgroundColor(Color.Black).borderRadius(12)
  }
}

@Component export struct VvImageRotationControls {
  @Prop angle: number = 0
  onRotateLeft: () => void = () => {}
  onRotateRight: () => void = () => {}
  onReset: () => void = () => {}
  build() {
    Row() {
      Column({ space: 5 }) { Image($r('app.media.vv_rotate_left')).width(30).height(30); Text('Left').fontSize(10).fontColor(Color.White) }
        .layoutWeight(1).onClick(this.onRotateLeft)
      Column({ space: 4 }) { Image($r('app.media.vv_rotate_reset')).width(27).height(27); Text(`${this.angle}° · Reset`).fontSize(10)
        .fontColor(Color.White) }.layoutWeight(1).onClick(this.onReset)
      Column({ space: 5 }) { Image($r('app.media.vv_rotate_right')).width(30).height(30); Text('Right').fontSize(10).fontColor(Color.White) }
        .layoutWeight(1).onClick(this.onRotateRight)
    }.width('100%').height(82).backgroundColor(Color.Black).borderRadius(12)
  }
}

@Component export struct VvHealthTaskEditor {
  @Prop title: ResourceStr = 'Wake up early'
  @Prop taskEnabled: boolean = true
  @Prop targetValue: ResourceStr = '08:00'
  onEnabledChange: (value: boolean) => void = () => {}
  onTarget: () => void = () => {}
  onComplete: () => void = () => {}
  build() {
    Column({ space: 14 }) {
      Row() { Text(this.title).fontSize(18).fontWeight(600).layoutWeight(1); Toggle({ type: ToggleType.Switch, isOn: this.taskEnabled })
        .onChange(this.onEnabledChange) }.width('100%').height(62).padding({ left: 16, right: 16 }).backgroundColor(Color.White).borderRadius(16)
      Row() { Text('Target setting').fontSize(15).fontWeight(500).layoutWeight(1); Text(this.targetValue).fontSize(15)
        Text(' >').fontSize(19).fontColor('#8D949D') }.width('100%').height(62).padding({ left: 16, right: 16 })
        .backgroundColor(Color.White).borderRadius(16).onClick(this.onTarget)
      Button('Complete').width('100%').height(48).fontColor('#0667F9').backgroundColor('#E8EBEF').onClick(this.onComplete)
    }.width('100%').padding(12).backgroundColor('#D0D2D5').borderRadius(18)
  }
}

@Component export struct VvHealthCheckInDialog {
  @Prop title: ResourceStr = 'Drink water'
  @Prop description: ResourceStr = 'Complete today’s health task'
  @Prop done: boolean = false
  onCheckIn: () => void = () => {}
  onClose: () => void = () => {}
  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column() { Text('HEALTH').fontSize(13).fontWeight(700).fontColor(Color.White) }.width('100%').height(188)
        .backgroundColor('#65B99A').justifyContent(FlexAlign.Center)
      Column({ space: 8 }) {
        Text(this.title).fontSize(20).fontWeight(700)
        Text(this.description).fontSize(12).fontColor('#7A8490')
        Button(this.done ? 'Completed' : 'Check in').width('100%').height(44).margin({ top: 6 })
          .backgroundColor(this.done ? '#ADB4BC' : '#0A67F6').onClick(this.onCheckIn)
      }.width('92%').padding(16).backgroundColor(Color.White).borderRadius(22).margin({ bottom: 12 })
      Button('X').width(34).height(34).borderRadius(17).backgroundColor('#66000000').position({ x: 274, y: 10 }).onClick(this.onClose)
    }.width('100%').height(300).backgroundColor('#65B99A').borderRadius(22).clip(true)
  }
}
