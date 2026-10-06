/* Visual-preserving, app-decoupled variants. See per-candidate original snapshots. */

@Component
export struct VvCommunityHotListItem {
  @Prop rank: number = 1
  @Prop icon: ResourceStr = ''
  @Prop stateIcon: ResourceStr = ''
  @Prop trendIcon: ResourceStr = ''
  @Prop title: ResourceStr = '热门话题标题'
  @Prop content: ResourceStr = '话题摘要内容'
  @Prop clickCount: ResourceStr = '12.8万'
  @Prop showDetail: boolean = false
  onPress: () => void = () => {}
  private isTopThree(): boolean { return this.rank <= 3 }
  private isDetailed(): boolean { return this.showDetail || this.isTopThree() }
  build() {
    Row() {
      Text(`${this.rank}`).fontSize(18).fontWeight(500)
        .fontColor(this.isTopThree() ? '#F04438' : '#667085').textAlign(TextAlign.End).width(28)
      Row() {
        if (this.isDetailed()) {
          if (this.icon !== '') {
            Image(this.icon).width(48).height(48).borderRadius(10).objectFit(ImageFit.Cover)
          } else {
            Column() { Text('热').fontColor(Color.White).fontWeight(FontWeight.Bold) }
              .width(48).height(48).borderRadius(10).backgroundColor('#F04438').justifyContent(FlexAlign.Center)
          }
        }
        Column({ space: 5 }) {
          Row() {
            Text(this.title).fontSize(16).fontWeight(FontWeight.Normal).maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
            if (this.stateIcon !== '') { Image(this.stateIcon).height(16).width(16).margin({ left: 5 }) }
          }.width('100%').justifyContent(FlexAlign.Start)
          if (this.isDetailed()) {
            Text(this.content).fontSize(12).fontWeight(FontWeight.Normal).fontColor('#98A2B3')
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          }
        }.alignItems(HorizontalAlign.Start).margin({ left: this.isDetailed() ? 10 : 0 }).layoutWeight(1)
      }.layoutWeight(1).margin({ left: 10 }).justifyContent(FlexAlign.Start)
      Row() {
        Text(this.clickCount).fontSize(12).textAlign(TextAlign.End).fontColor('#98A2B3')
        if (this.trendIcon !== '') { Image(this.trendIcon).width(14).height(14) }
      }.height('100%').borderRadius(8).margin({ right: 4 })
    }.width('100%').height(this.isDetailed() ? 72 : 52).onClick(this.onPress)
  }
}

@Component
export struct VvPedometerCurrentSituation {
  @Prop title: ResourceStr = '步行数据'
  @Prop stepsLabel: ResourceStr = '当前步数'
  @Prop currentSteps: ResourceStr = '8,642 步'
  @Prop startLabel: ResourceStr = '起点位置'
  @Prop startPosition: ResourceStr = '科技园南门'
  @Prop locationLabel: ResourceStr = '当前位置'
  @Prop currentLocation: ResourceStr = '滨河公园'
  build() {
    Row() {
      Column() {
        Text(this.title).width('100%').height(30).fontSize(14).fontColor('#98A2B3')
          .fontWeight(400).textAlign(TextAlign.Start).margin({ top: 12, bottom: 6, left: 16 })
        Row() {
          Text(this.stepsLabel).width('38%').fontSize(15).fontColor('#344054').fontWeight(600)
          Text(this.currentSteps).width('62%').fontSize(20).fontColor('#1677FF').fontWeight(600)
            .textAlign(TextAlign.Start)
        }.width('100%').height(52).margin({ left: 16 })
        Divider().color('#EAECF0').strokeWidth(1).margin({ left: 16, right: 16 })
        Row() {
          Text(this.startLabel).width('38%').fontSize(15).fontColor('#344054').fontWeight(600)
          Text(this.startPosition).width('62%').fontSize(14).fontColor('#1677FF').fontWeight(600)
            .textOverflow({ overflow: TextOverflow.Ellipsis }).maxLines(1)
        }.width('100%').height(52).margin({ left: 16 })
        Divider().color('#EAECF0').strokeWidth(1).margin({ left: 16, right: 16 })
        Row() {
          Text(this.locationLabel).width('38%').fontSize(15).fontColor('#344054').fontWeight(600)
          Text(this.currentLocation).width('62%').fontSize(14).fontColor('#1677FF').fontWeight(600)
            .textOverflow({ overflow: TextOverflow.Ellipsis }).maxLines(1)
        }.width('100%').height(52).margin({ left: 16 })
      }.width('92%').borderRadius(16).backgroundColor(Color.White)
    }.width('100%').height(220).margin({ top: 8 }).justifyContent(FlexAlign.Center)
  }
}

@Component
export struct VvApplicationFileTab {
  @Prop inputLabel: ResourceStr = '请输入文件内容'
  @Prop outputLabel: ResourceStr = '读取到的文件内容'
  @Prop writeText: ResourceStr = '写入文件'
  @Prop readText: ResourceStr = '读取文件'
  @Prop output: string = ''
  @State content: string = ''
  onWrite: (content: string) => void = () => {}
  onRead: () => void = () => {}
  build() {
    Column() {
      Text(this.inputLabel).width('100%').height(22).fontColor('#182431').fontWeight(500).fontSize(16)
        .fontFamily('HarmonyHeiTi-Medium').lineHeight(22).textAlign(TextAlign.Start)
        .margin({ top: 13, bottom: 13 })
      TextArea({ text: this.content }).width('100%').height(139).borderRadius(24)
        .backgroundColor('#F5F7FA').onChange((value: string) => { this.content = value })
      Text(this.outputLabel).width('100%').height(22).fontSize(16).lineHeight(22).fontWeight(500)
        .margin({ top: 13, bottom: 13 })
      TextArea({ text: this.output }).width('100%').height(139).backgroundColor('#F5F7FA')
        .borderRadius(24).enableKeyboardOnFocus(false)
      Column() {
        Button(this.writeText).width('100%').height(40).onClick(() => { this.onWrite(this.content) })
        Button(this.readText).width('100%').height(40).margin({ top: 12 }).onClick(this.onRead)
      }.width('100%').margin({ top: 24 })
    }.width('100%').padding({ left: 12, right: 12, bottom: 16 })
  }
}

@Component
export struct VvPictureSort {
  @Prop title: ResourceStr = '最近照片'
  @Prop moreText: ResourceStr = '更多'
  @Prop images: ResourceStr[] = []
  onMore: () => void = () => {}
  build() {
    Column() {
      Row() {
        Text(this.title).width('60%').fontSize(20).fontWeight(FontWeight.Normal).fontColor('#182431')
        Text(this.moreText).layoutWeight(1).textAlign(TextAlign.End).fontSize(14)
          .fontWeight(FontWeight.Lighter).lineHeight(20).opacity(0.55).onClick(this.onMore)
      }.width('100%').margin({ top: 14, bottom: 10 })
      Grid() {
        ForEach(this.images, (image: ResourceStr) => {
          GridItem() { Image(image).width('100%').height('100%').objectFit(ImageFit.Cover).borderRadius(10) }
        })
        if (this.images.length === 0) {
          ForEach([0, 1, 2, 3], (index: number) => {
            GridItem() {
              Column() { Text(`${index + 1}`).fontColor('#98A2B3') }.width('100%').height('100%')
                .backgroundColor(index % 2 === 0 ? '#EAECF0' : '#F2F4F7').justifyContent(FlexAlign.Center)
            }
          })
        }
      }.columnsTemplate('1fr 1fr').rowsTemplate('1fr 1fr').columnsGap(8).rowsGap(8)
        .width('100%').height(260).margin({ bottom: 12 })
    }.width('100%')
  }
}

@Component
export struct VvMovieSort {
  @Prop title: ResourceStr = '最近电影'
  @Prop images: ResourceStr[] = []
  build() {
    Column() {
      Text(this.title).width('100%').margin({ top: 14, bottom: 10 }).fontSize(20)
        .fontWeight(FontWeight.Normal).fontColor('#182431')
      Grid() {
        ForEach(this.images, (image: ResourceStr) => {
          GridItem() { Image(image).width('100%').height('100%').objectFit(ImageFit.Cover).borderRadius(8) }
        })
        if (this.images.length === 0) {
          ForEach([0, 1, 2, 3, 4, 5], (index: number) => {
            GridItem() {
              Column() { Text(`${index + 1}`).fontColor('#98A2B3') }.width('100%').height('100%')
                .backgroundColor(index % 2 === 0 ? '#EAECF0' : '#F2F4F7').justifyContent(FlexAlign.Center)
            }
          })
        }
      }.columnsTemplate('1fr 1fr 1fr').rowsTemplate('1fr 1fr').columnsGap(8).rowsGap(8)
        .width('100%').height(220).margin({ bottom: 12 })
    }.width('100%')
  }
}
