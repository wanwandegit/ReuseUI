/* Batch 07: source-specific visual variants retained after union/dedup review. */

export class VvScanTarget {
  x: number = 0
  y: number = 0
  selected: boolean = false
  constructor(x: number, y: number, selected: boolean = false) {
    this.x = x
    this.y = y
    this.selected = selected
  }
}

@Component export struct VvScanCodeOverlay {
  @Prop targets: VvScanTarget[] = [new VvScanTarget(54, 38, true), new VvScanTarget(198, 92)]
  onSelect: (index: number) => void = () => {}
  build() {
    Stack() {
      ForEach(this.targets, (target: VvScanTarget, index: number) => {
        Stack() {
          Circle().width(target.selected ? 42 : 34).height(target.selected ? 42 : 34)
            .fill(target.selected ? '#157AF6' : '#CCFFFFFF')
          Circle().width(13).height(13).fill(target.selected ? Color.White : '#157AF6')
        }
        .position({ x: target.x, y: target.y })
        .onClick(() => this.onSelect(index))
      })
    }
    .width('100%').height(150).backgroundColor('#29343D').borderRadius(12).clip(true)
  }
}

@Component export struct VvScanMaskLayer {
  @Prop windowWidth: number = 190
  @Prop windowHeight: number = 120
  build() {
    Stack() {
      Column().width('100%').height('100%').backgroundColor('#88000000')
      Column().width(this.windowWidth).height(this.windowHeight).borderWidth(2).borderColor(Color.White)
        .borderRadius(14).backgroundColor('#16000000')
      Text('Align the code inside the frame').fontSize(11).fontColor(Color.White)
        .position({ x: 44, y: 132 })
    }.width('100%').height(168).backgroundColor('#5A6670').borderRadius(12).clip(true)
  }
}

@Component export struct VvScanBottomBar {
  @Prop flashlightOn: boolean = false
  @Prop albumEnabled: boolean = true
  onFlashlight: (value: boolean) => void = () => {}
  onAlbum: () => void = () => {}
  build() {
    Row() {
      Column({ space: 5 }) {
        Stack() {
          Circle().width(48).height(48).fill(this.flashlightOn ? '#157AF6' : '#44FFFFFF')
          Text(this.flashlightOn ? 'ON' : 'OFF').fontSize(10).fontColor(Color.White).fontWeight(700)
        }
        Text('Flashlight').fontSize(11).fontColor(Color.White)
      }.layoutWeight(1).onClick(() => this.onFlashlight(!this.flashlightOn))
      if (this.albumEnabled) {
        Column({ space: 5 }) {
          Stack() { Circle().width(48).height(48).fill('#44FFFFFF'); Text('IMG').fontSize(10).fontColor(Color.White) }
          Text('Gallery').fontSize(11).fontColor(Color.White)
        }.layoutWeight(1).onClick(this.onAlbum)
      }
    }.width('100%').height(92).padding({ left: 30, right: 30, top: 10, bottom: 8 })
      .backgroundColor('#D9222931').borderRadius(16)
  }
}

@Component export struct VvScanLineIndicator {
  @Prop progress: number = 52
  build() {
    Stack() {
      Column().width('100%').height('100%').backgroundColor('#17232D')
      Column().width('88%').height(2).backgroundColor('#2EA5FF')
        .shadow({ radius: 16, color: '#2EA5FF', offsetX: 0, offsetY: 0 })
        .position({ x: 18, y: this.progress })
      Row().width('72%').height(26).backgroundColor('#223EA9EF').blur(12)
        .position({ x: 42, y: this.progress - 12 })
    }.width('100%').height(120).borderRadius(12).clip(true)
  }
}

@Component export struct VvKnockShareGuideCard {
  @Prop title: ResourceStr = 'Tap devices together to share'
  @Prop description: ResourceStr = 'Keep both devices unlocked and close to each other.'
  @Prop step: number = 1
  onNext: () => void = () => {}
  build() {
    Row() {
      Stack() {
        Circle().width(62).height(62).fill('#EAF2FF')
        Text(`${this.step}`).fontSize(24).fontWeight(700).fontColor('#2168F3')
      }
      Column({ space: 6 }) {
        Text(this.title).fontSize(15).fontWeight(600).fontColor('#182431').maxLines(2)
        Text(this.description).fontSize(11).fontColor('#77808E').maxLines(2)
      }.layoutWeight(1).alignItems(HorizontalAlign.Start).margin({ left: 14 })
      Button('Next').height(34).fontSize(11).backgroundColor('#2168F3').onClick(this.onNext)
    }.width('100%').height(102).padding(14).backgroundColor(Color.White).borderRadius(20)
      .shadow({ radius: 12, color: '#16000000', offsetY: 4 })
  }
}

export class VvShareRecordField {
  label: string = ''
  value: string = ''
  constructor(label: string, value: string) { this.label = label; this.value = value }
}
@Component export struct VvDynamicRecordList {
  @Prop records: string[] = ['Phone number', 'Email address', 'Delivery address']
  onAdd: () => void = () => {}
  onRemove: (index: number) => void = () => {}
  build() {
    Column({ space: 8 }) {
      ForEach(this.records, (record: string, index: number) => {
        Row() {
          Text(`${index + 1}`).fontSize(11).fontColor(Color.White).width(24).height(24).textAlign(TextAlign.Center)
            .backgroundColor('#2168F3').borderRadius(12)
          Text(record).fontSize(14).layoutWeight(1).margin({ left: 10 })
          Button('-').width(30).height(30).fontSize(16).fontColor('#E55252').backgroundColor('#FFF0F0')
            .onClick(() => this.onRemove(index))
        }.width('100%').height(42).padding({ left: 10, right: 6 }).backgroundColor('#F7F9FC').borderRadius(12)
      })
      Button('+ Add field').width('100%').height(38).fontSize(12).fontColor('#2168F3').backgroundColor('#EDF3FF')
        .onClick(this.onAdd)
    }.width('100%')
  }
}
@Component export struct VvMusicMiniPlayer {
  @Prop cover: ResourceStr = ''
  @Prop title: ResourceStr = 'Blue Hour'
  @Prop artist: ResourceStr = 'Daily Music'
  @Prop playing: boolean = false
  @Prop progress: number = 36
  onPlayPause: () => void = () => {}
  onNext: () => void = () => {}
  build() {
    Column() {
      Row() {
        if (this.cover !== '') { Image(this.cover).width(50).height(50).borderRadius(9).objectFit(ImageFit.Cover) }
        else { Stack() { Column().width(50).height(50).backgroundColor('#6D91B5').borderRadius(9); Text('MUSIC')
          .fontSize(9).fontColor(Color.White) } }
        Column({ space: 4 }) { Text(this.title).fontSize(14).fontWeight(600); Text(this.artist).fontSize(10)
          .fontColor('#8290A2') }.layoutWeight(1).alignItems(HorizontalAlign.Start).margin({ left: 10 })
        Button() { Image(this.playing ? $r('app.media.vv_player_pause') : $r('app.media.vv_player_play')).width(21).height(21) }
          .width(38).height(38).borderRadius(19).backgroundColor('#526985').onClick(this.onPlayPause)
        Button() { Image($r('app.media.vv_player_next')).width(20).height(20) }.width(34).height(34)
          .backgroundColor(Color.Transparent).onClick(this.onNext)
      }.width('100%')
      Progress({ value: this.progress, total: 100, type: ProgressType.Linear }).height(3).color('#526985')
        .backgroundColor('#DCE3EB').margin({ top: 8 })
    }.width('100%').padding(10).backgroundColor('#F5F8FC').borderRadius(14)
  }
}

export class VvMasonryItem {
  title: string = ''
  heightValue: number = 100
  colorValue: string = '#DCE5EE'
  constructor(title: string, heightValue: number, colorValue: string) {
    this.title = title; this.heightValue = heightValue; this.colorValue = colorValue
  }
}

@Component export struct VvMasonryGrid {
  @Prop leftItems: VvMasonryItem[] = [new VvMasonryItem('Design', 108, '#D9E8F6'), new VvMasonryItem('Home', 76, '#F1DEC9')]
  @Prop rightItems: VvMasonryItem[] = [new VvMasonryItem('Travel', 78, '#DDEBD8'), new VvMasonryItem('Fashion', 106, '#E8DCEF')]
  onSelect: (column: number, index: number) => void = () => {}
  build() {
    Row({ space: 10 }) {
      Column({ space: 10 }) { ForEach(this.leftItems, (item: VvMasonryItem, index: number) => {
        Column() { Text(item.title).fontSize(14).fontWeight(600).fontColor('#263342') }.width('100%').height(item.heightValue)
          .padding(12).justifyContent(FlexAlign.End).alignItems(HorizontalAlign.Start).backgroundColor(item.colorValue)
          .borderRadius(14).onClick(() => this.onSelect(0, index)) }) }.layoutWeight(1)
      Column({ space: 10 }) { ForEach(this.rightItems, (item: VvMasonryItem, index: number) => {
        Column() { Text(item.title).fontSize(14).fontWeight(600).fontColor('#263342') }.width('100%').height(item.heightValue)
          .padding(12).justifyContent(FlexAlign.End).alignItems(HorizontalAlign.Start).backgroundColor(item.colorValue)
          .borderRadius(14).onClick(() => this.onSelect(1, index)) }) }.layoutWeight(1)
    }.width('100%').alignItems(VerticalAlign.Top)
  }
}

@Component export struct VvBirthDatePickerDialog {
  @Prop title: ResourceStr = 'Date of birth'
  @Prop year: number = 2000
  @Prop month: number = 8
  @Prop day: number = 12
  onCancel: () => void = () => {}
  onConfirm: () => void = () => {}
  build() {
    Column() {
      Text(this.title).fontSize(20).fontWeight(700).width('100%').margin({ bottom: 14 })
      Row({ space: 8 }) {
        Column() { Text(`${this.year - 1}`).fontSize(12).fontColor('#A0A6AF'); Text(`${this.year}`).fontSize(18).fontWeight(600)
          .margin({ top: 10, bottom: 10 }); Text(`${this.year + 1}`).fontSize(12).fontColor('#A0A6AF') }.layoutWeight(1)
        Column() { Text(`${this.month - 1}`).fontSize(12).fontColor('#A0A6AF'); Text(`${this.month}`).fontSize(18).fontWeight(600)
          .margin({ top: 10, bottom: 10 }); Text(`${this.month + 1}`).fontSize(12).fontColor('#A0A6AF') }.layoutWeight(1)
        Column() { Text(`${this.day - 1}`).fontSize(12).fontColor('#A0A6AF'); Text(`${this.day}`).fontSize(18).fontWeight(600)
          .margin({ top: 10, bottom: 10 }); Text(`${this.day + 1}`).fontSize(12).fontColor('#A0A6AF') }.layoutWeight(1)
      }.width('100%').height(88).backgroundColor('#F5F6F8').borderRadius(14)
      Row() { Button('Cancel').layoutWeight(1).backgroundColor(Color.Transparent).fontColor('#0A59F7').onClick(this.onCancel)
        Button('Confirm').layoutWeight(1).backgroundColor(Color.Transparent).fontColor('#0A59F7').onClick(this.onConfirm) }
        .width('100%').margin({ top: 12 })
    }.width('100%').padding(20).backgroundColor(Color.White).borderRadius(28)
  }
}

@Component export struct VvGenderChoiceDialog {
  @Prop title: ResourceStr = 'Gender'
  @Prop choices: string[] = ['Female', 'Male', 'Prefer not to say']
  @Prop selectedIndex: number = 0
  onSelect: (index: number) => void = () => {}
  onConfirm: () => void = () => {}
  build() {
    Column() {
      Text(this.title).fontSize(20).fontWeight(700).width('100%').margin({ bottom: 10 })
      ForEach(this.choices, (choice: string, index: number) => {
        Row() { Text(choice).fontSize(15).layoutWeight(1); Radio({ value: `${index}`, group: 'gender' })
          .checked(index === this.selectedIndex).onChange(() => this.onSelect(index)) }.width('100%').height(46)
          .borderWidth({ bottom: 1 }).borderColor('#EEF0F3').onClick(() => this.onSelect(index))
      })
      Button('Confirm').width('100%').height(42).margin({ top: 12 }).backgroundColor('#0A59F7').onClick(this.onConfirm)
    }.width('100%').padding(20).backgroundColor(Color.White).borderRadius(28)
  }
}

export class VvHobbyChoice {
  label: string = ''
  checked: boolean = false
  constructor(label: string, checked: boolean = false) { this.label = label; this.checked = checked }
}

@Component export struct VvHobbyMultiSelectDialog {
  @Prop title: ResourceStr = 'Hobbies and interests'
  @Prop choices: VvHobbyChoice[] = [new VvHobbyChoice('Music', true), new VvHobbyChoice('Reading'),
    new VvHobbyChoice('Travel', true), new VvHobbyChoice('Sports')]
  onToggle: (index: number, value: boolean) => void = () => {}
  onCancel: () => void = () => {}
  onConfirm: () => void = () => {}
  build() {
    Column() {
      Text(this.title).fontSize(20).fontWeight(700).width('100%').margin({ bottom: 8 })
      ForEach(this.choices, (choice: VvHobbyChoice, index: number) => {
        Row() { Text(choice.label).fontSize(15).layoutWeight(1); Toggle({ type: ToggleType.Checkbox, isOn: choice.checked })
          .onChange((value: boolean) => this.onToggle(index, value)) }.width('100%').height(44)
          .borderWidth({ bottom: 1 }).borderColor('#EEF0F3')
      })
      Row() { Button('Cancel').layoutWeight(1).backgroundColor(Color.Transparent).fontColor('#0A59F7').onClick(this.onCancel)
        Button('Confirm').layoutWeight(1).backgroundColor(Color.Transparent).fontColor('#0A59F7').onClick(this.onConfirm) }
        .width('100%').margin({ top: 10 })
    }.width('100%').padding(20).backgroundColor(Color.White).borderRadius(28)
  }
}

@Component export struct VvSaveConfirmDialog {
  @Prop title: ResourceStr = 'Save changes?'
  @Prop message: ResourceStr = 'Your profile information has been modified.'
  @Prop destructive: boolean = false
  onCancel: () => void = () => {}
  onConfirm: () => void = () => {}
  build() {
    Column() {
      Stack() { Circle().width(52).height(52).fill(this.destructive ? '#FFF0F0' : '#EAF2FF'); Text(this.destructive ? '!' : 'OK')
        .fontSize(14).fontWeight(700).fontColor(this.destructive ? '#D94848' : '#0A59F7') }
      Text(this.title).fontSize(20).fontWeight(700).margin({ top: 12 })
      Text(this.message).fontSize(13).fontColor('#7A8492').textAlign(TextAlign.Center).margin({ top: 8, bottom: 16 })
      Row({ space: 10 }) { Button('Cancel').layoutWeight(1).height(42).fontColor('#263342').backgroundColor('#F0F2F5')
          .onClick(this.onCancel); Button(this.destructive ? 'Discard' : 'Save').layoutWeight(1).height(42)
          .backgroundColor(this.destructive ? '#D94848' : '#0A59F7').onClick(this.onConfirm) }.width('100%')
    }.width('100%').padding(20).backgroundColor(Color.White).borderRadius(28)
  }
}
