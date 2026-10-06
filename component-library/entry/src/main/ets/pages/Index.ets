import {
  VvLinkageClassifyItem, VvLinkageCourseItem, VvPictureThumbnail,
  VvPieBubbleAlign, VvPieButtonAlign, VvPieCardLayout, VvPieChatBubble,
  VvPieIconButton, VvPieImageCard, VvRankingHeader, VvRankingItem, VvScanCapsuleButton,
  VvScanLabel, VvShareFormItem
} from '../components/variants/InitialVisualVariants'
import {
  VvNewsLoadMore, VvNewsRefreshLoadState, VvNewsTabBar,
  VvScanLoading, VvScanTitle, VvSwiperDescription, VvSwiperTopBar, VvWaterFlowItem, VvWaterSwiper
} from '../components/variants/SecondVisualVariants'
import {
  VvApplicationFileTab, VvCommunityHotListItem, VvMovieSort, VvPedometerCurrentSituation, VvPictureSort
} from '../components/variants/ThirdVisualVariants'
import {
  VvBipolarSlider, VvCartCheckout, VvCartProductItem, VvCommunityHotTitle,
  VvCommunitySearchBar, VvConversationComposer, VvConversationItem, VvPrizeDialogContent,
  VvRankingTitle, VvWaterClassify, VvWaterSearch, VvWeekCalendar
} from '../components/variants/FourthVisualVariants'
import {
  VvAchievementGrid, VvCampusBuildingInfo, VvLoginBrandHeader,
  VvLoginFormPanel, VvMediaBanner, VvMusicControlArea, VvMusicPlayList, VvNewsCard,
  VvPedometerCompletion, VvPieBreadcrumb, VvScanPickerDialog, VvVideoShortcutStrip
} from '../components/variants/FifthVisualVariants'
import {
  VvCampusImageStack, VvCommunityBottomTabs, VvCommunityMicroBlog, VvHealthTargetTimePicker,
  VvHealthTaskList, VvHealthTaskTemplatePicker, VvImageAdjustmentTabs, VvMineProfileHeader,
  VvMineSettingItem, VvMusicAlbumHeader, VvPieHamburgerMenu, VvPublicFilesPanel,
  VvRecommendedVideoGrid, VvShortVideoActionRail, VvStepGoalDialog, VvZoomableImage
} from '../components/variants/SixthVisualVariants'
import {
  VvBirthDatePickerDialog, VvDynamicRecordList, VvGenderChoiceDialog,
  VvHobbyMultiSelectDialog, VvKnockShareGuideCard, VvMasonryGrid, VvMusicMiniPlayer,
  VvSaveConfirmDialog, VvScanBottomBar, VvScanCodeOverlay, VvScanLineIndicator, VvScanMaskLayer
} from '../components/variants/SeventhVisualVariants'
import {
  VvCampusImageDialog, VvCampusMapPanel, VvCampusSwiperCard, VvCampusTransitRoutes, VvCampusZoneCarousel, VvCropRatioSelector, VvHealthCheckInDialog,
  VvHealthTaskEditor, VvImageRotationControls, VvLotteryWheel
} from '../components/variants/FinalVisualVariants'

@Entry
@Component
struct Index {
  @State selectedRank: boolean = false
  @State selectedCategory: boolean = true
  @State selectedNews: number = 0
  @State selectedSwiper: number = 0
  @State communityFound: boolean = true
  @State waterCategory: number = 0
  @State sliderValue: number = 15
  @State cartCount: number = 1
  @State cartChecked: boolean = false
  @State weekDay: number = 0
  @State musicProgress: number = 35
  @State musicPlaying: boolean = false
  @State shortcutIndex: number = 0
  @State completionProgress: number = 36
  @State hamburgerExpanded: boolean = true
  @State communityTab: number = 1
  @State mineToggle: boolean = false
  @State adjustIndex: number = 0
  @State adjustValues: number[] = [51, 80, 68]
  @State scanFlash: boolean = false
  @State miniPlayerPlaying: boolean = false
  @State genderIndex: number = 0
  @State campusPanelExpanded: boolean = true
  @State campusZoneIndex: number = 0
  @State cropIndex: number = 0
  @State rotationAngle: number = 0
  @State healthTaskEnabled: boolean = true
  @State currentPage: number = 0

  @Builder ShowcaseTitle(index: string, name: string, source: string) {
    Column({ space: 3 }) {
      Row({ space: 8 }) {
        Text(index).fontSize(11).fontColor(Color.White).padding({ left: 7, right: 7, top: 3, bottom: 3 })
          .backgroundColor('#315EFB').borderRadius(8)
        Text(name).fontSize(15).fontWeight(FontWeight.Bold).fontColor('#182431')
      }.width('100%')
      Text(source).fontSize(10).fontColor('#8A94A3').width('100%')
    }.width('100%').alignItems(HorizontalAlign.Start).margin({ bottom: 10 })
  }

  build() {
    Column() {
      Column({ space: 3 }) {
        Text('Visual Variant Library').fontSize(23).fontWeight(FontWeight.Bold).fontColor('#182431')
        Text(`Component ${this.currentPage + 1} / 87 · OpenHarmony API 23`).fontSize(11).fontColor('#7A869A')
      }.width('100%').padding({ left: 18, right: 18, top: 14, bottom: 12 }).alignItems(HorizontalAlign.Start)
      Scroll() {
        Column({ space: 14 }) {
          if (this.currentPage === 0) {
            Column() {
              this.ShowcaseTitle('01', 'PieIconButton', 'pie-design')
              Row({ space: 12 }) {
                VvPieIconButton({ icon: $r('app.media.vv_search'), description: 'Vertical', alignMode: VvPieButtonAlign.Vertical })
                VvPieIconButton({ icon: $r('app.media.vv_search'), description: 'Horizontal', alignMode: VvPieButtonAlign.Horizontal })
              }
            }.showcaseCard()
          }
                    if (this.currentPage === 1) {
            Column() {
              this.ShowcaseTitle('02', 'PieImageCard', 'pie-design')
              VvPieImageCard({ image: $r('app.media.vv_demo_banner_1'), title: 'Vertical image card', description: 'Original touch scale and shadow', heightValue: 150 })
              Blank().height(10)
              VvPieImageCard({ image: $r('app.media.vv_demo_banner_2'), title: 'Horizontal image card', description: 'A distinct layout variant',
                layoutMode: VvPieCardLayout.Horizontal, heightValue: 108 })
            }.showcaseCard()
          }
                    if (this.currentPage === 2) {
            Column() {
              this.ShowcaseTitle('03', 'PieChatMessageBubble', 'pie-design')
              VvPieChatBubble({ avatar: $r('app.media.vv_demo_avatar'), sender: 'Alice', message: 'Original Pie bubble structure', timeText: '10:20' })
              VvPieChatBubble({ avatar: $r('app.media.vv_demo_profile'), sender: 'Me', message: 'Right aligned variant', timeText: '10:21',
                bubbleAlign: VvPieBubbleAlign.Right, boxColor: '#EAF1FF' })
            }.showcaseCard()
          }
                    if (this.currentPage === 3) {
            Column() { this.ShowcaseTitle('04', 'CustomButton', 'harmony-scan-kit'); VvScanCapsuleButton({ text: 'Start scanning' }) }.showcaseCard()
          }
                    if (this.currentPage === 4) {
            Column() { this.ShowcaseTitle('05', 'CustomLabel', 'harmony-scan-kit'); VvScanLabel({ text: 'Format' }) }.showcaseCard()
          }
                    if (this.currentPage === 5) {
            Column() { this.ShowcaseTitle('06', 'FormItem', 'harmony-share-kit'); VvShareFormItem({ label: 'Device name', value: 'Harmony device' }) }.showcaseCard()
          }
                    if (this.currentPage === 6) {
            Column() { this.ShowcaseTitle('07', 'ThumbnailView', 'sample-picture-preview'); VvPictureThumbnail({ image: $r('app.media.vv_demo_zoom'), widthValue: 96, heightValue: 96 }) }.showcaseCard()
          }
                    if (this.currentPage === 7) {
            Column() { this.ShowcaseTitle('08', 'ListHeaderComponent', 'codelab-ranking'); VvRankingHeader() }.showcaseCard()
          }
                    if (this.currentPage === 8) {
            Column() {
              this.ShowcaseTitle('09', 'ListItemComponent', 'codelab-ranking')
              VvRankingItem({ index: 1, name: 'ArkUI component', vote: '128', selected: this.selectedRank,
                onPress: () => { this.selectedRank = !this.selectedRank } })
              VvRankingItem({ index: 4, name: 'Visual variant', vote: '96' })
            }.showcaseCard()
          }
                    if (this.currentPage === 9) {
            Column() {
              this.ShowcaseTitle('10', 'ClassifyItem', 'second-level-linkage')
              Row() {
                VvLinkageClassifyItem({ name: 'Popular', selected: this.selectedCategory,
                  onPress: () => { this.selectedCategory = true } }).layoutWeight(1)
                VvLinkageClassifyItem({ name: 'New', selected: !this.selectedCategory,
                  onPress: () => { this.selectedCategory = false } }).layoutWeight(1)
              }.width('100%')
            }.showcaseCard()
          }
                    if (this.currentPage === 10) {
            Column() { this.ShowcaseTitle('11', 'CourseItem', 'second-level-linkage'); VvLinkageCourseItem({ image: $r('app.media.vv_demo_course'), courseName: 'ArkUI reusable component course', price: 99 }) }.showcaseCard()
          }
                    if (this.currentPage === 11) {
            Column() {
              this.ShowcaseTitle('12', 'ScanLoading', 'harmony-scan-kit')
              Column() { VvScanLoading({ panelHeight: 150 }) }.width('100%').height(190).borderRadius(14).clip(true)
            }.showcaseCard()
          }
                    if (this.currentPage === 12) {
            Column() {
              this.ShowcaseTitle('13', 'ScanTitle', 'harmony-scan-kit')
              Column() { VvScanTitle({ resultCount: 2, marginTop: 10 }) }.width('100%').height(70)
                .backgroundColor(Color.Black).borderRadius(12)
            }.showcaseCard()
          }
                    if (this.currentPage === 13) {
            Column() {
              this.ShowcaseTitle('14', 'NewsTabBar', 'codelab-news-data')
              VvNewsTabBar({ selectedIndex: this.selectedNews, onChange: (index: number) => { this.selectedNews = index } })
            }.showcaseCard()
          }
                    if (this.currentPage === 14) {
            Column() { this.ShowcaseTitle('15', 'CustomRefreshLoadLayout', 'codelab-news-data'); VvNewsRefreshLoadState({ icon: $r('app.media.vv_rank_refresh'), text: '下拉刷新' }) }.showcaseCard()
          }
                    if (this.currentPage === 15) {
            Column() { this.ShowcaseTitle('16', 'LoadMoreLayout', 'codelab-news-data'); VvNewsLoadMore({ icon: $r('app.media.vv_rank_refresh') }) }.showcaseCard()
          }
                    if (this.currentPage === 16) {
            Column() { this.ShowcaseTitle('17', 'SwiperComponent', 'codelab-water-flow'); VvWaterSwiper({ images: [$r('app.media.vv_demo_banner_1'), $r('app.media.vv_demo_banner_2'), $r('app.media.vv_demo_banner_3')] }) }.showcaseCard()
          }
                    if (this.currentPage === 17) {
            Column() { this.ShowcaseTitle('18', 'FlowItemComponent', 'codelab-water-flow'); VvWaterFlowItem({ image: $r('app.media.vv_demo_product_1'), title: 'Original water-flow product', discount: 'Second item half price' }) }.showcaseCard()
          }
                    if (this.currentPage === 18) {
            Column() {
              this.ShowcaseTitle('19', 'TopBar', 'codelab-swiper')
              VvSwiperTopBar({ selectedIndex: this.selectedSwiper, onChange: (index: number) => { this.selectedSwiper = index } })
            }.showcaseCard()
          }
                    if (this.currentPage === 19) {
            Column() {
              this.ShowcaseTitle('20', 'DescriptionView', 'codelab-swiper')
              Column() { VvSwiperDescription({ title: 'Movie title' }) }.width('100%').backgroundColor('#171A21').borderRadius(12)
            }.showcaseCard()
          }
                    if (this.currentPage === 20) {
            Column() {
              this.ShowcaseTitle('21', 'HotListItemView', 'multi-community-application')
              VvCommunityHotListItem({ rank: 1, title: 'ArkUI visual component library',
                content: 'Preserve upstream visual differences', icon: $r('app.media.vv_demo_course'), clickCount: '12.8万' })
              VvCommunityHotListItem({ rank: 6, title: 'Normal ranking row', clickCount: '2.4万' })
            }.showcaseCard()
          }
                    if (this.currentPage === 21) {
            Column() {
              this.ShowcaseTitle('22', 'CurrentSituation', 'codelab-pedometer')
              VvPedometerCurrentSituation()
            }.showcaseCard()
          }
                    if (this.currentPage === 22) {
            Column() {
              this.ShowcaseTitle('23', 'ApplicationFileTab', 'codelab-files-manager')
              VvApplicationFileTab({ output: 'Preview output is injected by the host.' })
            }.showcaseCard()
          }
                    if (this.currentPage === 23) {
            Column() {
              this.ShowcaseTitle('24', 'PictureSort', 'codelab-swiper')
              VvPictureSort({ images: [$r('app.media.vv_demo_photo_1'), $r('app.media.vv_demo_photo_2')] })
            }.showcaseCard()
          }
                    if (this.currentPage === 24) {
            Column() {
              this.ShowcaseTitle('25', 'MovieSort', 'codelab-swiper')
              VvMovieSort({ images: [$r('app.media.vv_demo_movie_1'), $r('app.media.vv_demo_movie_2'), $r('app.media.vv_demo_movie_3')] })
            }.showcaseCard()
          }
                    if (this.currentPage === 25) {
            Column() { this.ShowcaseTitle('26', 'ConversationItem', 'multi-device-communication');
              VvConversationItem({ avatar: $r('app.media.vv_demo_avatar'), name: 'Harmony User', message: 'A preserved conversation row', time: '10:28' }) }.showcaseCard()
          }
                    if (this.currentPage === 26) {
            Column() { this.ShowcaseTitle('27', 'ConversationDetailBottom', 'multi-device-communication');
              VvConversationComposer() }.showcaseCard()
          }
                    if (this.currentPage === 27) {
            Column() { this.ShowcaseTitle('28', 'SearchBarView', 'multi-community-application');
              VvCommunitySearchBar() }.showcaseCard()
          }
                    if (this.currentPage === 28) {
            Column() { this.ShowcaseTitle('29', 'HotTitleView', 'multi-community-application');
              VvCommunityHotTitle({ firstSelected: this.communityFound,
                onChange: (first: boolean) => { this.communityFound = first } }) }.showcaseCard()
          }
                    if (this.currentPage === 29) {
            Column() { this.ShowcaseTitle('30', 'SearchComponent', 'codelab-water-flow'); VvWaterSearch() }.showcaseCard()
          }
                    if (this.currentPage === 30) {
            Column() { this.ShowcaseTitle('31', 'ClassifyComponent', 'codelab-water-flow');
              Column() { VvWaterClassify({ selectedIndex: this.waterCategory,
                onChange: (index: number) => { this.waterCategory = index } }) }.width('100%').padding(12)
                .backgroundColor('#E84026').borderRadius(12) }.showcaseCard()
          }
                    if (this.currentPage === 31) {
            Column() { this.ShowcaseTitle('32', 'TitleComponent', 'codelab-ranking'); VvRankingTitle() }.showcaseCard()
          }
                    if (this.currentPage === 32) {
            Column() { this.ShowcaseTitle('33', 'SliderComponent', 'codelab-image-edit');
              VvBipolarSlider({ currentValue: this.sliderValue, onChange: (value: number) => { this.sliderValue = value } });
              Text(`value: ${this.sliderValue}`).fontSize(11).fontColor('#667085').width('100%').textAlign(TextAlign.Center) }.showcaseCard()
          }
                    if (this.currentPage === 33) {
            Column() { this.ShowcaseTitle('34', 'ProductItemView', 'shopping-cart-v2');
              VvCartProductItem({ image: $r('app.media.vv_demo_product_2'), count: this.cartCount, checked: this.cartChecked,
                onCountChange: (delta: number) => { this.cartCount = Math.max(0, this.cartCount + delta) },
                onCheckedChange: (checked: boolean) => { this.cartChecked = checked } }) }.showcaseCard()
          }
                    if (this.currentPage === 34) {
            Column() { this.ShowcaseTitle('35', 'StatisticsView', 'shopping-cart-v2');
              VvCartCheckout({ buyCount: this.cartCount, money: this.cartCount * 99, allChecked: this.cartChecked,
                onAllChecked: (checked: boolean) => { this.cartChecked = checked } }) }.showcaseCard()
          }
                    if (this.currentPage === 35) {
            Column() { this.ShowcaseTitle('36', 'WeekCalendarComponent', 'codelab-healthy-life');
              VvWeekCalendar({ selectedDay: this.weekDay, onSelect: (index: number) => { this.weekDay = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 36) {
            Column() { this.ShowcaseTitle('37', 'PrizeDialog', 'codelab-canvas-component'); VvPrizeDialogContent({ image: $r('app.media.vv_lottery_cake') }) }.showcaseCard()
          }
                    if (this.currentPage === 37) {
            Column() { this.ShowcaseTitle('38', 'PieBreadcrumb', 'pie-design'); VvPieBreadcrumb() }.showcaseCard()
          }
                    if (this.currentPage === 38) {
            Column() { this.ShowcaseTitle('39', 'PickerDialog', 'harmony-scan-kit'); VvScanPickerDialog() }.showcaseCard()
          }
                    if (this.currentPage === 39) {
            Column() { this.ShowcaseTitle('40', 'ControlAreaComponent', 'codelab-music-home');
              VvMusicControlArea({ progress: this.musicProgress, playing: this.musicPlaying,
                onProgressChange: (value: number) => { this.musicProgress = value },
                onPlayPause: () => { this.musicPlaying = !this.musicPlaying } }) }.showcaseCard()
          }
                    if (this.currentPage === 40) {
            Column() { this.ShowcaseTitle('41', 'PlayList', 'codelab-music-home'); VvMusicPlayList() }.showcaseCard()
          }
                    if (this.currentPage === 41) {
            Column() { this.ShowcaseTitle('42', 'IconView', 'multi-video-application');
              VvVideoShortcutStrip({ selectedIndex: this.shortcutIndex,
                onSelect: (index: number) => { this.shortcutIndex = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 42) {
            Column() { this.ShowcaseTitle('43', 'NewsItem', 'codelab-news-data'); VvNewsCard({ images: [$r('app.media.vv_demo_news'), $r('app.media.vv_demo_photo_1'), $r('app.media.vv_demo_photo_2')] }) }.showcaseCard()
          }
                    if (this.currentPage === 43) {
            Column() { this.ShowcaseTitle('44', 'CompletionStatus', 'codelab-pedometer');
              VvPedometerCompletion({ progress: this.completionProgress,
                onSetTarget: () => { this.completionProgress = Math.min(100, this.completionProgress + 5) } }) }.showcaseCard()
          }
                    if (this.currentPage === 44) {
            Column() { this.ShowcaseTitle('45', 'LoginTitle', 'codelab-login'); VvLoginBrandHeader({ logo: $r('app.media.vv_demo_login') }) }.showcaseCard()
          }
                    if (this.currentPage === 45) {
            Column() { this.ShowcaseTitle('46', 'LoginBottom', 'codelab-login'); VvLoginFormPanel() }.showcaseCard()
          }
                    if (this.currentPage === 46) {
            Column() { this.ShowcaseTitle('47', 'Banner', 'codelab-swiper'); VvMediaBanner({ image: $r('app.media.vv_demo_banner_3') }) }.showcaseCard()
          }
                    if (this.currentPage === 47) {
            Column() { this.ShowcaseTitle('48', 'BuildListItem', 'codelab-ox-horn-campus'); VvCampusBuildingInfo({ buildingImage: $r('app.media.vv_demo_campus_1') }) }.showcaseCard()
          }
                    if (this.currentPage === 48) {
            Column() { this.ShowcaseTitle('49', 'AchievementComponent', 'codelab-healthy-life'); VvAchievementGrid() }.showcaseCard()
          }
                    if (this.currentPage === 49) {
            Column() { this.ShowcaseTitle('50', 'PieHamburgerMenu', 'pie-design');
              VvPieHamburgerMenu({ expanded: this.hamburgerExpanded,
                onToggle: () => { this.hamburgerExpanded = !this.hamburgerExpanded } }) }.showcaseCard()
          }
                    if (this.currentPage === 50) {
            Column() { this.ShowcaseTitle('51', 'AlbumComponent', 'codelab-music-home'); VvMusicAlbumHeader({ cover: $r('app.media.vv_music_album') }) }.showcaseCard()
          }
                    if (this.currentPage === 51) {
            Column() { this.ShowcaseTitle('52', 'RecommendedVideo', 'multi-video-application'); VvRecommendedVideoGrid() }.showcaseCard()
          }
                    if (this.currentPage === 52) {
            Column() { this.ShowcaseTitle('53', 'MircoBlogView', 'multi-community-application'); VvCommunityMicroBlog({ avatar: $r('app.media.vv_demo_avatar') }) }.showcaseCard()
          }
                    if (this.currentPage === 53) {
            Column() { this.ShowcaseTitle('54', 'TabContentView', 'multi-community-application');
              VvCommunityBottomTabs({ selectedIndex: this.communityTab,
                onChange: (index: number) => { this.communityTab = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 54) {
            Column() { this.ShowcaseTitle('55', 'InputDialog', 'codelab-pedometer'); VvStepGoalDialog() }.showcaseCard()
          }
                    if (this.currentPage === 55) {
            Column() { this.ShowcaseTitle('56', 'MineTitleView', 'codelab-login'); VvMineProfileHeader({ avatar: $r('app.media.vv_demo_profile') }) }.showcaseCard()
          }
                    if (this.currentPage === 56) {
            Column() { this.ShowcaseTitle('57', 'MineItem', 'codelab-login');
              VvMineSettingItem({ switchEnabled: this.mineToggle, onToggle: (value: boolean) => { this.mineToggle = value } }) }.showcaseCard()
          }
                    if (this.currentPage === 57) {
            Column() { this.ShowcaseTitle('58', 'PublicFilesTab', 'codelab-files-manager'); VvPublicFilesPanel({ heroImage: $r('app.media.vv_demo_files'), selectedImage: $r('app.media.vv_demo_folder') }) }.showcaseCard()
          }
                    if (this.currentPage === 58) {
            Column() { this.ShowcaseTitle('59', 'ImageItemView', 'sample-picture-preview'); VvZoomableImage({ image: $r('app.media.vv_demo_zoom') }) }.showcaseCard()
          }
                    if (this.currentPage === 59) {
            Column() { this.ShowcaseTitle('60', 'CommentView', 'codelab-swiper');
              Row() { Blank().layoutWeight(1); VvShortVideoActionRail({ avatar: $r('app.media.vv_demo_avatar') }) }.width('100%').height(250).backgroundColor('#D97738') }.showcaseCard()
          }
                    if (this.currentPage === 60) {
            Column() { this.ShowcaseTitle('61', 'ImageAnimation', 'codelab-ox-horn-campus'); VvCampusImageStack({ images: [$r('app.media.vv_demo_campus_1'), $r('app.media.vv_demo_campus_2'), $r('app.media.vv_demo_campus_3')] }) }.showcaseCard()
          }
                    if (this.currentPage === 61) {
            Column() { this.ShowcaseTitle('62', 'AdjustContentView', 'codelab-image-edit');
              VvImageAdjustmentTabs({ selectedIndex: this.adjustIndex, values: this.adjustValues,
                onSelect: (index: number) => { this.adjustIndex = index },
                onValueChange: (index: number, value: number) => { this.adjustValues[index] = Math.round(value) } }) }.showcaseCard()
          }
                    if (this.currentPage === 62) {
            Column() { this.ShowcaseTitle('63', 'TaskListComponent', 'codelab-healthy-life'); VvHealthTaskList() }.showcaseCard()
          }
                    if (this.currentPage === 63) {
            Column() { this.ShowcaseTitle('64', 'AddTaskComponent', 'codelab-healthy-life'); VvHealthTaskTemplatePicker() }.showcaseCard()
          }
                    if (this.currentPage === 64) {
            Column() { this.ShowcaseTitle('65', 'TargetSettingDialog', 'codelab-healthy-life'); VvHealthTargetTimePicker() }.showcaseCard()
          }
                    if (this.currentPage === 65) {
            Column() { this.ShowcaseTitle('66', 'CodeLayout', 'harmony-scan-kit'); VvScanCodeOverlay() }.showcaseCard()
          }
                    if (this.currentPage === 66) {
            Column() { this.ShowcaseTitle('67', 'MaskLayer', 'harmony-scan-kit'); VvScanMaskLayer() }.showcaseCard()
          }
                    if (this.currentPage === 67) {
            Column() { this.ShowcaseTitle('68', 'ScanBottom', 'harmony-scan-kit');
              VvScanBottomBar({ flashlightOn: this.scanFlash,
                onFlashlight: (value: boolean) => { this.scanFlash = value } }) }.showcaseCard()
          }
                    if (this.currentPage === 68) {
            Column() { this.ShowcaseTitle('69', 'ScanLine', 'harmony-scan-kit'); VvScanLineIndicator() }.showcaseCard()
          }
                    if (this.currentPage === 69) {
            Column() { this.ShowcaseTitle('70', 'KnockShareGuideCard', 'harmony-share-kit'); VvKnockShareGuideCard() }.showcaseCard()
          }
                    if (this.currentPage === 70) {
            Column() { this.ShowcaseTitle('71', 'MoreRecord', 'harmony-share-kit'); VvDynamicRecordList() }.showcaseCard()
          }
                    if (this.currentPage === 71) {
            Column() { this.ShowcaseTitle('72', 'Player', 'codelab-music-home');
              VvMusicMiniPlayer({ cover: $r('app.media.vv_music_album'), playing: this.miniPlayerPlaying,
                onPlayPause: () => { this.miniPlayerPlaying = !this.miniPlayerPlaying } }) }.showcaseCard()
          }
                    if (this.currentPage === 72) {
            Column() { this.ShowcaseTitle('73', 'WaterFlowComponent', 'codelab-water-flow'); VvMasonryGrid() }.showcaseCard()
          }
                    if (this.currentPage === 73) {
            Column() { this.ShowcaseTitle('74', 'BirthDatePickerDialog', 'codelab-multiple-dialog'); VvBirthDatePickerDialog() }.showcaseCard()
          }
                    if (this.currentPage === 74) {
            Column() { this.ShowcaseTitle('75', 'GenderChoiceDialog', 'codelab-multiple-dialog');
              VvGenderChoiceDialog({ selectedIndex: this.genderIndex,
                onSelect: (index: number) => { this.genderIndex = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 75) {
            Column() { this.ShowcaseTitle('76', 'HobbyMultiSelectDialog', 'codelab-multiple-dialog'); VvHobbyMultiSelectDialog() }.showcaseCard()
          }
                    if (this.currentPage === 76) {
            Column() { this.ShowcaseTitle('77', 'SaveConfirmDialog', 'codelab-multiple-dialog'); VvSaveConfirmDialog() }.showcaseCard()
          }
                    if (this.currentPage === 77) {
            Column() { this.ShowcaseTitle('78', 'ImageView', 'codelab-ox-horn-campus'); VvCampusImageDialog({ images: [$r('app.media.vv_demo_campus_1'), $r('app.media.vv_demo_campus_2'), $r('app.media.vv_demo_campus_3')] }) }.showcaseCard()
          }
                    if (this.currentPage === 78) {
            Column() { this.ShowcaseTitle('79', 'CustomPanel', 'codelab-ox-horn-campus');
              VvCampusMapPanel({ expanded: this.campusPanelExpanded,
                onToggle: () => { this.campusPanelExpanded = !this.campusPanelExpanded } }) }.showcaseCard()
          }
                    if (this.currentPage === 79) {
            Column() { this.ShowcaseTitle('80', 'SwiperListItem', 'codelab-ox-horn-campus'); VvCampusSwiperCard({ images: [$r('app.media.vv_demo_campus_1'), $r('app.media.vv_demo_campus_2'), $r('app.media.vv_demo_campus_3')] }) }.showcaseCard()
          }
                    if (this.currentPage === 80) {
            Column() { this.ShowcaseTitle('81', 'Trains', 'codelab-ox-horn-campus'); VvCampusTransitRoutes() }.showcaseCard()
          }
                    if (this.currentPage === 81) {
            Column() { this.ShowcaseTitle('82', 'Zones', 'codelab-ox-horn-campus');
              VvCampusZoneCarousel({ selectedIndex: this.campusZoneIndex,
                onSelect: (index: number) => { this.campusZoneIndex = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 82) {
            Column() { this.ShowcaseTitle('83', 'LotteryWheelCanvas', 'codelab-canvas-component'); VvLotteryWheel() }.showcaseCard()
          }
                    if (this.currentPage === 83) {
            Column() { this.ShowcaseTitle('84', 'CropRatioSelector', 'codelab-image-edit');
              VvCropRatioSelector({ selectedIndex: this.cropIndex,
                onSelect: (index: number) => { this.cropIndex = index } }) }.showcaseCard()
          }
                    if (this.currentPage === 84) {
            Column() { this.ShowcaseTitle('85', 'ImageRotationControls', 'codelab-image-edit');
              VvImageRotationControls({ angle: this.rotationAngle,
                onRotateLeft: () => { this.rotationAngle -= 90 }, onRotateRight: () => { this.rotationAngle += 90 },
                onReset: () => { this.rotationAngle = 0 } }) }.showcaseCard()
          }
                    if (this.currentPage === 85) {
            Column() { this.ShowcaseTitle('86', 'EditTaskComponent', 'codelab-healthy-life');
              VvHealthTaskEditor({ taskEnabled: this.healthTaskEnabled,
                onEnabledChange: (value: boolean) => { this.healthTaskEnabled = value } }) }.showcaseCard()
          }
                    if (this.currentPage === 86) {
            Column() { this.ShowcaseTitle('87', 'TaskClockDialog', 'codelab-healthy-life'); VvHealthCheckInDialog() }.showcaseCard()
          }
          }.width('100%').padding({ left: 14, right: 14, bottom: 24 })
      }.layoutWeight(1).width('100%')
      Column({ space: 6 }) {
        Slider({ value: this.currentPage, min: 0, max: 86, step: 1 })
          .width('100%').selectedColor('#315EFB').trackColor('#DDE3EC')
          .onChange((value: number) => { this.currentPage = Math.round(value) })
        Row({ space: 10 }) {
          Button('Previous').layoutWeight(1).height(38).fontSize(12)
            .fontColor(this.currentPage === 0 ? '#AAB1BC' : '#315EFB').backgroundColor('#EEF2FF')
            .enabled(this.currentPage > 0).onClick(() => { this.currentPage-- })
          Text(`${this.currentPage + 1} / 87`).width(68).fontSize(12).fontWeight(600)
            .fontColor('#344054').textAlign(TextAlign.Center)
          Button('Next').layoutWeight(1).height(38).fontSize(12)
            .fontColor(this.currentPage === 86 ? '#AAB1BC' : Color.White).backgroundColor('#315EFB')
            .enabled(this.currentPage < 86).onClick(() => { this.currentPage++ })
        }.width('100%')
      }.width('100%').padding({ left: 16, right: 16, top: 7, bottom: 10 }).backgroundColor(Color.White)
        .borderWidth({ top: 1 }).borderColor('#E6EAF0')
    }.width('100%').height('100%').backgroundColor('#F4F6FA')
  }
}

@Extend(Column)
function showcaseCard() {
  .width('100%').padding(14).borderRadius(18).backgroundColor(Color.White)
  .alignItems(HorizontalAlign.Start).shadow({ radius: 8, color: '#0F172A12', offsetX: 0, offsetY: 3 })
}
