/*
 * Visual-preserving variants adapted from the upstream OpenHarmony samples.
 * Layout trees and interaction styles are intentionally kept distinct.
 */

export enum VvPieButtonAlign { Horizontal, Vertical }
export enum VvPieCardLayout { Vertical, Horizontal }
export enum VvPieBubbleAlign { Left, Right }

@Component
struct VvPieIcon {
  @Prop src: ResourceStr = ''
  @Prop iconSize: number = 32
  @Prop iconRadius: number = 8
  build() {
    if (this.src !== '') {
      Image(this.src).size({ width: this.iconSize, height: this.iconSize }).borderRadius(this.iconRadius)
    } else {
      Row().size({ width: this.iconSize, height: this.iconSize }).borderRadius(this.iconRadius)
        .backgroundColor('#E2E8F0')
    }
  }
}

@Component
export struct VvPieIconButton {
  @Prop icon: ResourceStr = ''
  @Prop description: string = ''
  @Prop alignMode: VvPieButtonAlign = VvPieButtonAlign.Vertical
  @Prop radius: number = 4
  @Prop iconSize: number = 24
  @Prop descriptionSize: number = 12
  @Prop backgroundColorValue: ResourceColor = '#FFFFFF'
  @Prop textColor: ResourceColor = '#182431'
  @Prop iconColor: ResourceColor = '#315EFB'
  @Prop paddingValue: number = 4
  @Prop stateEffectEnabled: boolean = true
  onPress: () => void = () => {}
  build() {
    Button({ type: ButtonType.Normal }) {
      if (this.alignMode === VvPieButtonAlign.Vertical) {
        Column({ space: 4 }) {
          if (this.icon !== '') { Image(this.icon).size({ width: this.iconSize, height: this.iconSize }).fillColor(this.iconColor) }
          Text(this.description).fontSize(this.descriptionSize).fontColor(this.textColor)
        }
      } else {
        Row({ space: 4 }) {
          if (this.icon !== '') { Image(this.icon).size({ width: this.iconSize, height: this.iconSize }).fillColor(this.iconColor) }
          Text(this.description).fontSize(this.descriptionSize).fontColor(this.textColor)
        }
      }
    }.backgroundColor(this.backgroundColorValue).padding(this.paddingValue).stateEffect(this.stateEffectEnabled)
      .borderRadius(this.radius).onClick(this.onPress)
  }
}

@Component
export struct VvPieImageCard {
  @State cardScale: number = 1
  @Prop image: ResourceStr = ''
  @Prop title: string = ''
  @Prop description: string = ''
  @Prop layoutMode: VvPieCardLayout = VvPieCardLayout.Vertical
  @Prop widthValue: Length = '100%'
  @Prop heightValue: Length = 180
  @Prop imageSize: number = 100
  @Prop radius: number = 8
  @Prop touchEffect: boolean = true
  @Prop backgroundColorValue: ResourceColor = '#FFFFFF'
  @Prop textColor: ResourceColor = '#182431'
  @Prop secondaryColor: ResourceColor = '#64748B'
  onPress: () => void = () => {}
  build() {
    if (this.layoutMode === VvPieCardLayout.Vertical) {
      Column() {
        if (this.image !== '') {
          Image(this.image).width('100%').height(this.imageSize).objectFit(ImageFit.Cover)
            .borderRadius({ topLeft: this.radius, topRight: this.radius })
        }
        this.CardBody()
      }.width(this.widthValue).height(this.heightValue).backgroundColor(this.backgroundColorValue)
        .borderRadius(this.radius).shadow(ShadowStyle.OUTER_DEFAULT_SM).scale({ x: this.cardScale, y: this.cardScale })
        .onTouch((event: TouchEvent) => this.handleTouch(event)).onClick(this.onPress)
    } else {
      Row() {
        if (this.image !== '') {
          Image(this.image).width(this.imageSize).height('100%').objectFit(ImageFit.Cover)
            .borderRadius({ topLeft: this.radius, bottomLeft: this.radius })
        }
        this.CardBody()
      }.width(this.widthValue).height(this.heightValue).backgroundColor(this.backgroundColorValue)
        .borderRadius(this.radius).shadow(ShadowStyle.OUTER_DEFAULT_SM).scale({ x: this.cardScale, y: this.cardScale })
        .onTouch((event: TouchEvent) => this.handleTouch(event)).onClick(this.onPress)
    }
  }
  @Builder CardBody() {
    Column({ space: 4 }) {
      if (this.title !== '') { Text(this.title).fontColor(this.textColor).fontWeight(FontWeight.Bold).fontSize(16).width('100%').maxLines(2) }
      if (this.description !== '') { Text(this.description).fontColor(this.secondaryColor).fontSize(13).width('100%').maxLines(3) }
    }.padding(8).alignItems(HorizontalAlign.Start).layoutWeight(1)
  }
  handleTouch(event: TouchEvent): void {
    if (this.touchEffect) {
      animateTo({ curve: Curve.EaseOut, duration: 120 }, () => {
        this.cardScale = event.type === TouchType.Down ? 0.98 : 1
      })
    }
  }
}

@Component
export struct VvPieChatBubble {
  @Prop message: string = ''
  @Prop sender: string = ''
  @Prop timeText: string = ''
  @Prop avatar: ResourceStr = ''
  @Prop bubbleAlign: VvPieBubbleAlign = VvPieBubbleAlign.Left
  @Prop radius: number = 8
  @Prop paddingValue: number = 12
  @Prop maxWidth: Length = '80%'
  @Prop boxColor: ResourceColor = '#FFFFFF'
  @Prop textColor: ResourceColor = '#182431'
  @Prop secondaryColor: ResourceColor = '#7A869A'
  @Prop bubbleBorderColor: ResourceColor = '#DDE3EC'
  build() {
    Row() {
      if (this.bubbleAlign === VvPieBubbleAlign.Left) { VvPieIcon({ src: this.avatar }).margin(this.radius) }
      Column() {
        if (this.sender !== '') { Text(this.sender).fontColor(this.secondaryColor).fontSize(10).margin(4) }
        Column() {
          Text(this.message).constraintSize({ maxWidth: this.maxWidth }).fontColor(this.textColor).fontSize(12)
        }.shadow({ radius: 5, color: this.bubbleBorderColor }).borderRadius(this.radius).padding(this.paddingValue)
          .backgroundColor(this.boxColor)
        if (this.timeText !== '') { Text(this.timeText).fontColor(this.secondaryColor).fontSize(9).margin(4) }
      }.alignItems(this.bubbleAlign === VvPieBubbleAlign.Left ? HorizontalAlign.Start : HorizontalAlign.End)
      if (this.bubbleAlign === VvPieBubbleAlign.Right) { VvPieIcon({ src: this.avatar }).margin(this.radius) }
    }.width('100%').margin(this.radius / 2)
      .justifyContent(this.bubbleAlign === VvPieBubbleAlign.Right ? FlexAlign.End : FlexAlign.Start)
  }
}

@Component
export struct VvScanCapsuleButton {
  @Prop text: ResourceStr = ''
  @Prop compactWidth: boolean = true
  @Prop wideWidth: number = 448
  @Prop buttonHeight: number = 40
  onPress: () => void = () => {}
  build() {
    Column() {
      Button(this.text).height(this.buttonHeight).type(ButtonType.Capsule).width(this.compactWidth ? '100%' : this.wideWidth)
        .backgroundColor($r('sys.color.ohos_id_color_button_normal'))
        .fontColor($r('sys.color.ohos_id_color_text_primary_activated')).margin({ bottom: 10 }).onClick(this.onPress)
    }.margin(this.compactWidth ? { right: 16, left: 16 } : { right: 0, left: 0 })
  }
}

@Component
export struct VvScanLabel {
  @Prop text: ResourceStr = ''
  build() {
    Column() {
      Text(this.text).fontSize(14).fontColor(0x000000).textAlign(TextAlign.Start).width(65)
    }.justifyContent(FlexAlign.Center).height(34)
  }
}

@Component
export struct VvShareFormItem {
  @Prop label: string = ''
  @Prop value: string = ''
  @Prop labelWidth: string = '40%'
  onPress: () => void = () => {}
  build() {
    Row() {
      Row() { Text(this.label) }.width(this.labelWidth)
      Row() { Text(this.value).fontColor('#64748B') }.width('60%').justifyContent(FlexAlign.End)
    }.width('100%').height(50).alignItems(VerticalAlign.Center).justifyContent(FlexAlign.SpaceBetween)
      .onClick(this.onPress)
  }
}

@Reusable
@Component
export struct VvPictureThumbnail {
  @Prop image: ResourceStr = ''
  @Prop widthValue: Length = 88
  @Prop heightValue: Length = 88
  @Prop radius: number = 8
  onPress: () => void = () => {}
  build() {
    Column() {
      if (this.image !== '') { Image(this.image).width(this.widthValue).height(this.heightValue).objectFit(ImageFit.Cover).borderRadius(this.radius) }
      else { Row().width(this.widthValue).height(this.heightValue).backgroundColor('#E2E8F0').borderRadius(this.radius) }
    }.onClick(this.onPress)
  }
}

@Component
export struct VvRankingHeader {
  @Prop numberText: string = 'No.'
  @Prop typeText: string = 'Name'
  @Prop voteText: string = 'Votes'
  @Prop paddingValue: Padding | Length = 0
  build() {
    Row() {
      Text(this.numberText).fontSize(12).width('20%').fontWeight(FontWeight.Medium).fontColor('#7A869A')
      Text(this.typeText).fontSize(12).width('55%').fontWeight(FontWeight.Medium).fontColor('#7A869A')
      Text(this.voteText).fontSize(12).width('25%').fontWeight(FontWeight.Medium).fontColor('#7A869A')
    }.width('100%').height(40).padding(this.paddingValue)
  }
}

@Component
export struct VvRankingItem {
  @Prop index: number = 1
  @Prop name: string = 'Item'
  @Prop vote: string = ''
  @Prop selected: boolean = false
  onPress: () => void = () => {}
  build() {
    Row() {
      Column() {
        if (this.index <= 3) {
          Row() { Text(`${this.index}`).fontWeight(FontWeight.Bold).fontSize(12).fontColor(Color.White) }
            .justifyContent(FlexAlign.Center).borderRadius(14).size({ width: 28, height: 28 }).backgroundColor('#315EFB')
        } else {
          Text(`${this.index}`).lineHeight(28).textAlign(TextAlign.Center).width(28).fontWeight(FontWeight.Bold).fontSize(12)
        }
      }.width('20%').alignItems(HorizontalAlign.Start)
      Text(this.name).width('55%').fontWeight(FontWeight.Bolder).fontSize(15)
        .fontColor(this.selected ? '#315EFB' : '#182431')
      Text(this.vote).width('25%').fontWeight(FontWeight.Bold).fontSize(12)
        .fontColor(this.selected ? '#315EFB' : '#182431')
    }.height(56).width('100%').onClick(this.onPress)
  }
}

@Component
export struct VvLinkageClassifyItem {
  @Prop selected: boolean = false
  @Prop name: string = ''
  onPress: () => void = () => {}
  build() {
    Text(this.name).fontSize(14).fontColor(this.selected ? '#182431' : '#667085')
      .fontWeight(this.selected ? FontWeight.Bold : FontWeight.Regular).textAlign(TextAlign.Center)
      .backgroundColor(this.selected ? '#FFFFFF' : '#F3F5F8').width('100%').height(52).onClick(this.onPress)
  }
}

@Component
export struct VvLinkageCourseItem {
  @Prop image: ResourceStr = ''
  @Prop courseName: string = ''
  @Prop price: number = 0
  @Prop freeText: string = 'Free'
  @Prop currency: string = '¥'
  onPress: () => void = () => {}
  build() {
    Row() {
      if (this.image !== '') { Image(this.image).height('100%').aspectRatio(1).objectFit(ImageFit.Cover) }
      else { Row().height('100%').aspectRatio(1).backgroundColor('#E2E8F0') }
      Column() {
        Text(this.courseName).fontSize(14).fontColor('#182431').fontWeight(FontWeight.Medium)
          .maxLines(2).textOverflow({ overflow: TextOverflow.Clip }).lineHeight(20).width('100%')
        Text(this.price === 0 ? this.freeText : `${this.currency}${this.price}`)
          .fontSize(18).fontColor('#E84026').fontWeight(FontWeight.Medium)
      }.padding(12).layoutWeight(1).alignItems(HorizontalAlign.Start)
        .justifyContent(FlexAlign.SpaceBetween).height('100%')
    }.clip(true).borderRadius(12).backgroundColor(Color.White).width('100%').height(112).onClick(this.onPress)
  }
}
