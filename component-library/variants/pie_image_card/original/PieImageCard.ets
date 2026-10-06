/**
 * Copyright 2023 Pie Design Group
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { PieAnimationDuration } from '../../constants/PieAnimationDuration';
import { PieFontSize, PieFontWeight } from '../../constants/PieFontStyle';
import { PieRadius } from '../../constants/PieRadius';
import { PieColor } from '../../types/PieColor';

export enum PieImageCardLayoutMode {
  Vertical,
  Horizontal
}

@Component
export struct PieImageCard {
  @State pScale: number = 1;
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @StorageProp('PIE_BACKGROUND_COLOR') mBackgroundColor: string = PieColor.Background.toHex();
  @StorageProp('PIE_TEXT_SECONDARY_COLOR') mTextSecondaryColor: string = PieColor.TextSecondary.toHex();
  @BuilderParam customBuilder: (item: Object) => void = this.descriptionBody;
  @BuilderParam imageOverlay: (item: Object) => void = this.defaultImageOverlay;
  overlayAlign: Alignment = Alignment.Bottom;
  pImage: ResourceStr;
  pWidth: Length = null;
  pHeight: Length = null;
  @Prop pLayoutMode: PieImageCardLayoutMode = PieImageCardLayoutMode.Vertical;
  pImageHeight: Length = this.pLayoutMode == PieImageCardLayoutMode.Horizontal ? '100%' : 100;
  pImageWidth: Length = this.pLayoutMode == PieImageCardLayoutMode.Horizontal ? 100 : '100%';
  pTitle: ResourceStr = '';
  @Prop pItem: Object = new Object();
  @Prop pTouchEffect: boolean = true;
  pDescription: ResourceStr = '';
  @Prop pImageAspectRatio: number = -1;
  pRadius: Length = PieRadius.Mini;
  @Prop pImageBorderRadius: BorderRadiuses = this.pLayoutMode == PieImageCardLayoutMode.Horizontal
    ? {
      topLeft: this.pRadius,
      bottomLeft: this.pRadius
    }
    : {
      topLeft: this.pRadius,
      topRight: this.pRadius
    }
  @Prop pTitleSize: number = PieFontSize.Subtitle3;
  pHoverEffect: HoverEffect = HoverEffect.Auto;
  @Prop pDescriptionSize: number = PieFontSize.Subtitle3;
  @Prop titleMaxLines: number = 2;
  pTitleWeight: FontWeight = PieFontWeight.Headline7;
  pDescriptionWeight: FontWeight = PieFontWeight.Subtitle3;
  pShadow: ShadowOptions | ShadowStyle = ShadowStyle.OUTER_DEFAULT_SM;
  pOnClick: Function = () => {
  };
  pOnTouch: Function = () => {
  };
  pOnHover: (isHover: boolean, event: HoverEvent) => void = () => {
  };

  @Builder
  defaultImageOverlay() {
  }

  @Builder
  descriptionBody() {
    Column({ space: 4 }) {
      if (this.pTitle != '') {
        Text(this.pTitle)
          .fontColor(this.mTextColor)
          .fontWeight(this.pTitleWeight)
          .fontSize(this.pTitleSize)
          .width('100%')
          .maxLines(this.titleMaxLines)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      if (this.pDescription != '') {
        Text(this.pDescription)
          .fontColor(this.mTextSecondaryColor)
          .fontWeight(this.pDescriptionWeight)
          .fontSize(this.pDescriptionSize)
          .width('100%')
      }
    }
    .padding(8)
  }

  build() {
    if (this.pLayoutMode == PieImageCardLayoutMode.Vertical) {
      Column() {
        if (this.pImage) {
          Stack() {
            Image(this.pImage)
              .width(this.pImageWidth)
              .height(this.pImageHeight)
              .aspectRatio(this.pImageAspectRatio)
              .borderRadius(this.pImageBorderRadius)
            this.imageOverlay(this.pItem)
          }
          .alignContent(this.overlayAlign)
        }
        this.customBuilder(this.pItem)
      }
      .shadow(this.pShadow)
      .hoverEffect(this.pHoverEffect)
      .borderRadius(this.pRadius)
      .width(this.pWidth)
      .height(this.pHeight)
      .backgroundColor(this.mBackgroundColor)
      .scale({
        x: this.pScale,
        y: this.pScale
      })
      .onTouch((e: TouchEvent) => {
        if (this.pTouchEffect) {
          animateTo({ curve: Curve.EaseOut, duration: PieAnimationDuration.Fast }, () => {
            if (e.type == TouchType.Down) {
              this.pScale = 0.98;
            } else if (e.type == TouchType.Up) {
              this.pScale = 1;
            }
          });
        }
        this.pOnTouch.call(this, e);
      })
      .onHover((isHover: boolean, event: HoverEvent) => {
        this.pScale = isHover ? 1.02 : 1;
        this.pOnHover.call(this, isHover, event);
      })
      .onClick((e: ClickEvent) => {
        this.pOnClick.call(this, e);
      })
    } else {
      Row() {
        if (this.pImage) {
          Stack() {
            Image(this.pImage)
              .width(this.pImageWidth)
              .height(this.pImageHeight)
              .aspectRatio(this.pImageAspectRatio)
              .borderRadius(this.pImageBorderRadius)
            this.imageOverlay(this.pItem)
          }
          .alignContent(this.overlayAlign)
        }
        this.customBuilder(this.pItem)
      }
      .shadow(this.pShadow)
      .hoverEffect(this.pHoverEffect)
      .borderRadius(this.pRadius)
      .width(this.pWidth)
      .height(this.pHeight)
      .backgroundColor(this.mBackgroundColor)
      .scale({
        x: this.pScale,
        y: this.pScale
      })
      .onTouch((e: TouchEvent) => {
        if (this.pTouchEffect) {
          animateTo({ curve: Curve.EaseOut, duration: PieAnimationDuration.Fast }, () => {
            if (e.type == TouchType.Down) {
              this.pScale = 0.98;
            } else if (e.type == TouchType.Up) {
              this.pScale = 1;
            }
          });
        }
        this.pOnTouch.call(this, e);
      })
      .onHover((isHover: boolean) => {
        this.pScale = isHover ? 1.02 : 1;
        this.pOnHover.call(this, isHover);
      })
      .onClick((e: ClickEvent) => {
        this.pOnClick.call(this, e);
      })
    }

  }
}