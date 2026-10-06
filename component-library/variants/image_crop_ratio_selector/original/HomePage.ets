/*
 * Copyright (c) 2023 Huawei Device Co., Ltd.
 * Licensed under the Apache License,Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import { image } from '@kit.ImageKit';
import { IconStatus } from '../viewModel/IconListViewModel';
import { cropIconChangeList, menuIconList } from '../viewModel/IconListViewModel';
import Logger from '../utils/LoggerUtil';
import { RotateType, CropType, MainTabId } from '../viewModel/OptionViewModel';
import { square, banner, rectangle } from '../utils/CropUtil';
import { encode } from '../utils/EncodeUtil';
import getPixelMap from '../utils/DecodeUtil';
import { CommonConstants } from '../common/constant/CommonConstants';
import { SliderComponent } from '../view/SliderComponent';
import { BusinessError } from '@kit.BasicServicesKit';
import { hilog } from '@kit.PerformanceAnalysisKit';

const TAG: string = 'imageEdit';

@Entry
@Component
struct HomePage {
  @State currentIndex: number = 0;
  @State currentCropIndex: number = 0;
  @Provide('pixelMap') pixelMap?: image.PixelMap = undefined;
  @Provide('imageInfo') imageInfo: image.ImageInfo = {
    size: { height: 0, width: 0 },
    density: 0,
    stride: 0,
    alphaType: 0,
    pixelFormat: 0,
    mimeType: '',
    isHdr: false
  };
  @Provide('currentAdjustData') currentAdjustData: Array<number> =
    CommonConstants.ADJUST_SLIDER_VALUE.map((item: number) => item);
  @Provide('isPixelMapChange') @Watch('flushPixelMap') isPixelMapChange: boolean = false;
  menuIconChangeList = menuIconList;
  cropIconChange: Array<IconStatus> = cropIconChangeList;
  @State saveButtonOptions: SaveButtonOptions = {
    icon: SaveIconStyle.FULL_FILLED,
    text: SaveDescription.SAVE_IMAGE,
    buttonType: ButtonType.Capsule
  }
  @State @Watch('onValueChange') adjustValue: number = 0;
  @State selectMode: number = 1;
  @State lightValue: number = 0;
  @State contrastRatioValue: number = 0;
  @State saturateValue: number = 0;
  private imageWidth: number = 0;
  private imageHeight: number = 0;

  onValueChange() {
    if (this.selectMode === CommonConstants.SELECT_MODE_LIGHT) {
      this.lightValue = this.adjustValue
    } else if (this.selectMode === CommonConstants.SELECT_MODE_CONTRAST_RATIO) {
      this.contrastRatioValue = this.adjustValue
    } else {
      this.saturateValue = this.adjustValue
    }
  }

  @Builder
  NavigationTitle() {
    Row() {
      Text($r('app.string.image_edit'))
        .fontColor(Color.White)
        .fontSize($r('app.float.title_font_size'))
        .margin({
          top: $r('app.float.title_margin_top'),
          left: $r('app.float.title_margin_left')
        })
    }
  }

  @Builder
  TabBuilderMenu(index: number, name: string | Resource) {
    Column() {
      Image(this.currentIndex === index ? this.menuIconChangeList[index]?.chosen :
        this.menuIconChangeList[index]?.normal)
        .width(CommonConstants.TAB_MENU_WIDTH)
        .height(CommonConstants.TAB_MENU_WIDTH)

      Text(name)
        .fontColor(this.currentIndex === index ? Color.Blue : Color.White)
        .fontSize($r('app.float.category_font_size'))
        .margin({ top: $r('app.float.category_margin_top') })
    }
    .width(CommonConstants.LAYOUT_FULL_SCREEN)
  }

  async cropImage(proportion: CropType) {
    if (!this.pixelMap) {
      return;
    }
    const imageInfo = await this.pixelMap.getImageInfo();
    const size = imageInfo.size;
    const imageWidth = size?.width;
    const imageHeight = size?.height;
    switch (proportion) {
      case CropType.ORIGINAL_IMAGE:
        this.pixelInit();
        break;
      case CropType.SQUARE:
        if (this.pixelMap) {
          square(this.pixelMap, imageWidth, imageHeight).then(() => {
            this.flushPixelMapChange();
          });
        }
        break;
      case CropType.BANNER:
        if (this.pixelMap) {
          banner(this.pixelMap, imageWidth, imageHeight).then(() => {
            this.flushPixelMapChange();
          });
        }
        break;
      case CropType.RECTANGLE:
        if (this.pixelMap) {
          rectangle(this.pixelMap, imageWidth, imageHeight).then(() => {
            this.flushPixelMapChange();
          });
        }
        break;
      default:
        break;
    }
  }

  rotateImage(rotateType: RotateType) {
    if (rotateType === RotateType.CLOCKWISE) {
      if (!this.pixelMap) {
        return;
      }
      try {
        this.pixelMap.rotate(CommonConstants.CLOCK_WISE)
          .then(() => {
            this.flushPixelMapChange();
          })
      } catch (error) {
        Logger.error(TAG, `there is a error in rotate process with ${error?.code}`);
      }
    }
    if (rotateType === RotateType.ANTI_CLOCK) {
      if (!this.pixelMap) {
        return;
      }
      try {
        this.pixelMap.rotate(CommonConstants.ANTI_CLOCK)
          .then(() => {
            this.flushPixelMapChange();
          })
      } catch (error) {
        Logger.error(TAG, `there is a error in rotate process with ${error?.code}`);
      }
    }
  }

  flushPixelMapChange() {
    this.isPixelMapChange = !this.isPixelMapChange;
  }

  flushPixelMap() {
    const temp = this.pixelMap;
    this.pixelMap = undefined;
    this.pixelMap = temp;
    try {
      this.imageWidth = this.getUIContext().px2vp(this.pixelMap?.getImageInfoSync().size.width as number);
      this.imageHeight = this.getUIContext().px2vp(this.pixelMap?.getImageInfoSync().size.height as number);
    } catch (error) {
      Logger.error(TAG, `get image width and height failed ${error?.code}`);
    }
  }

  pixelInit() {
    getPixelMap(this.getUIContext())
      .then((pixelMap?: image.PixelMap) => {
        if (pixelMap) {
          this.isPixelMapChange = !this.isPixelMapChange;
          this.pixelMap = pixelMap;
          try {
            this.imageWidth = this.getUIContext().px2vp(pixelMap.getImageInfoSync().size.width);
            this.imageHeight = this.getUIContext().px2vp(pixelMap.getImageInfoSync().size.height);
          } catch (error) {
            Logger.error(TAG, `get image width and height failed ${error?.code}`);
          }
        }
        this.currentCropIndex = 0;
        this.currentAdjustData = CommonConstants.ADJUST_SLIDER_VALUE.map((item: number) => item);
      })
  }

  aboutToAppear() {
    this.pixelInit();
  }

  @Builder
  TitleNavigation() {
    Row({ space: CommonConstants.TITLE_SPACE }) {
      Button() {
        Image($r('app.media.ic_reset'))
          .width($r('app.float.title_image_width'))
          .height($r('app.float.title_image_height'))
      }
      .height(CommonConstants.LAYOUT_FULL_SCREEN)
      .type(ButtonType.Normal)
      .aspectRatio(1)
      .backgroundColor(Color.Transparent)
      .onClick(() => {
        this.pixelInit();
        this.adjustValue = 0;
        this.lightValue = 0;
        this.contrastRatioValue = 0;
        this.saturateValue = 0;
      })

      SaveButton(this.saveButtonOptions)
        .onClick(() => {
          this.getUIContext().showAlertDialog({
            title: $r('app.string.save_image'),
            message: $r('app.string.confirm_save'),
            alignment: DialogAlignment.Center,
            primaryButton: {
              value: $r('app.string.save'),
              action: () => {
                this.getUIContext()
                  .getComponentSnapshot()
                  .get('low', { scale: 1, waitUntilRenderFinished: true })
                  .then((pixelMap: image.PixelMap) => {
                    if (pixelMap) {
                      encode(this.getUIContext(), pixelMap);
                    }
                  })
                  .catch((error: BusinessError) => {
                    hilog.error(0x0000, 'HomePage',
                      `get snap shot failed, code=${error.code}, message=${error.message}`);
                  })
              }
            },
            secondaryButton: {
              value: $r('app.string.cancel'),
              action: () => {
                Logger.info(TAG, `cancel`);
              }
            }
          })
        })
    }
  }

  build() {
    Navigation() {
      Stack() {
        Column() {
          Column() {
            if (this.isPixelMapChange) {
              Image(this.pixelMap)
                .objectFit(ImageFit.None)
                .brightness(this.selectMode === CommonConstants.SELECT_MODE_LIGHT ? this.adjustValue / 200 + 1 :
                  this.lightValue / 200 + 1)
                .contrast(this.selectMode === CommonConstants.SELECT_MODE_CONTRAST_RATIO ? this.adjustValue / 200 + 1 :
                  this.contrastRatioValue / 200 + 1)
                .saturate(this.selectMode === CommonConstants.SELECT_MODE_EXPOSURE ? this.adjustValue / 200 + 1 :
                  this.saturateValue / 200 + 1)
                .width(this.imageWidth)
                .height(this.imageHeight)
                .id('low')
            } else {
              Image(this.pixelMap)
                .objectFit(ImageFit.None)
                .brightness(this.selectMode === CommonConstants.SELECT_MODE_LIGHT ? this.adjustValue / 200 + 1 :
                  this.lightValue / 200 + 1)
                .contrast(this.selectMode === CommonConstants.SELECT_MODE_CONTRAST_RATIO ? this.adjustValue / 200 + 1 :
                  this.contrastRatioValue / 200 + 1)
                .saturate(this.selectMode === CommonConstants.SELECT_MODE_EXPOSURE ? this.adjustValue / 200 + 1 :
                  this.saturateValue / 200 + 1)
                .width(this.imageWidth)
                .height(this.imageHeight)
                .id('low')
            }
          }
          .width(CommonConstants.LAYOUT_FULL_SCREEN)
          .height(CommonConstants.IMAGE_SHOW_HEIGHT)
          .justifyContent(FlexAlign.Center)

          Column() {
            Tabs({ barPosition: BarPosition.End }) {
              TabContent() {
                Row() {
                  ForEach(this.cropIconChange, (item: IconStatus, index?: number | undefined) => {
                    Image(this.currentCropIndex === index ? item?.chosen : item?.normal)
                      .width($r('app.float.crop_image_width'))
                      .height($r('app.float.crop_image_height'))
                      .onClick(() => {
                        if (typeof (index) === 'number') {
                          this.currentCropIndex = index;
                          this.cropImage(index);
                        }
                      })
                  }, (item: IconStatus) => JSON.stringify(item))
                }
                .width(CommonConstants.LAYOUT_FULL_SCREEN)
                .height(CommonConstants.LAYOUT_FULL_SCREEN)
                .justifyContent(FlexAlign.SpaceAround)
              }
              .tabBar(this.TabBuilderMenu(MainTabId.CROP, $r('app.string.crop')))

              TabContent() {
                Row() {
                  Image($r('app.media.ic_clockwise'))
                    .width($r('app.float.rotate_image_width'))
                    .height($r('app.float.rotate_image_height'))
                    .margin({ right: CommonConstants.EDIT_PAGE_HEIGHT })
                    .onClick(() => {
                      this.rotateImage(RotateType.CLOCKWISE);
                    })
                  Image($r('app.media.ic_anti_clockwise'))
                    .width($r('app.float.rotate_image_width'))
                    .height($r('app.float.rotate_image_height'))
                    .onClick(async () => {
                      this.rotateImage(RotateType.ANTI_CLOCK);
                    })
                }
                .justifyContent(FlexAlign.Center)
                .width(CommonConstants.LAYOUT_FULL_SCREEN)
                .height(CommonConstants.LAYOUT_FULL_SCREEN)
              }
              .tabBar(this.TabBuilderMenu(MainTabId.ROTATE, $r('app.string.rotate')))

              TabContent() {
                Column() {
                  Text(this.adjustValue.toString())
                    .fontColor(Color.White)
                    .margin({ top: $r('app.float.slider_margin_top') })
                    .fontSize($r('app.float.slider_font_size'))
                  SliderComponent({
                    blockSize: 16,
                    trackWidth: 280,
                    returnValue: this.adjustValue
                  })
                    .margin({ top: 20 })
                  Row() {
                    Column({ space: 5 }) {
                      Image(this.selectMode === CommonConstants.SELECT_MODE_LIGHT ?
                        $r('app.media.ic_brightness_filled') : $r('app.media.ic_brightness'))
                        .width(24)
                      Text($r('app.string.brightness'))
                        .fontColor(this.selectMode === CommonConstants.SELECT_MODE_LIGHT ? '#5291FF' : Color.White)
                        .fontSize(12)
                    }
                    .onClick(() => {
                      this.selectMode = CommonConstants.SELECT_MODE_LIGHT
                      this.adjustValue = this.lightValue
                    })

                    Column({ space: 5 }) {
                      Image(this.selectMode === CommonConstants.SELECT_MODE_CONTRAST_RATIO ?
                        $r('app.media.ic_transparency_filled') : $r('app.media.ic_transparency'))
                        .width(24)
                      Text($r('app.string.transparency'))
                        .fontColor(this.selectMode === CommonConstants.SELECT_MODE_CONTRAST_RATIO ? '#5291FF' :
                          Color.White)
                        .fontSize(12)
                    }
                    .onClick(() => {
                      this.selectMode = CommonConstants.SELECT_MODE_CONTRAST_RATIO
                      this.adjustValue = this.contrastRatioValue
                    })

                    Column({ space: 5 }) {
                      Image(this.selectMode === CommonConstants.SELECT_MODE_EXPOSURE ?
                        $r('app.media.ic_saturation_filled') : $r('app.media.ic_saturation'))
                        .width(24)

                      Text($r('app.string.saturation'))
                        .fontColor(this.selectMode === CommonConstants.SELECT_MODE_EXPOSURE ? '#5291FF' : Color.White)
                        .fontSize(12)
                    }
                    .onClick(() => {
                      this.selectMode = CommonConstants.SELECT_MODE_EXPOSURE
                      this.adjustValue = this.saturateValue
                    })
                  }
                  .width('100%')
                  .justifyContent(FlexAlign.SpaceAround)
                  .margin({ top: 20 })
                }
                .width('100%')
              }
              .tabBar(this.TabBuilderMenu(MainTabId.ADJUST, $r('app.string.adjust')))
            }
            .scrollable(false)
            .onChange((index: number) => {
              this.currentIndex = index;
            })
          }
          .width(CommonConstants.LAYOUT_FULL_SCREEN)
          .height(CommonConstants.EDIT_PAGE_HEIGHT)
          .backgroundColor(Color.Black)
        }
        .width(CommonConstants.LAYOUT_FULL_SCREEN)
        .height(CommonConstants.LAYOUT_FULL_SCREEN)
        .backgroundColor(Color.Black)
      }
    }
    .titleMode(NavigationTitleMode.Mini)
    .backgroundColor(Color.Black)
    .title(this.NavigationTitle())
    .hideBackButton(true)
    .menus(this.TitleNavigation())
  }
}