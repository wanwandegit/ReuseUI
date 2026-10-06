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
import MeasureText from '@ohos.measure';
import { PieBreadcrumbPath } from '../../types/PieBreadcrumbPath';
import { PieColor } from '../../types/PieColor';

@Component
export struct PieBreadcrumb {
  @Prop breadcrumbPath: PieBreadcrumbPath[] = [];
  @Prop breadCrumbSize: number = 12;
  @Prop iconSize: number = 14;
  @Prop breadcrumbPadding: number = 4;
  @BuilderParam customCrumb: (path: PieBreadcrumbPath, index: number) => void = this.defaultCrumb;
  @StorageProp('PIE_BACKGROUND_COLOR') mBackgroundColor: string = PieColor.Background.toHex();
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @StorageProp('PIE_TEXT_SECONDARY_COLOR') mTextSecondaryColor: string = PieColor.TextSecondary.toHex();
  @BuilderParam customSplitter: () => void = this.defaultSplitter;

  getPathWidth(index: number) {
    let temp = this.breadcrumbPath[index];
    let tempStr = temp.path;
    let textWidth = MeasureText.measureText({
      textContent: tempStr,
      fontSize: this.breadCrumbSize
    });
    if (temp.startIcon) textWidth += this.iconSize;
    if (temp.endIcon) textWidth += this.iconSize;
    textWidth += 2 * this.breadcrumbPadding;
    return textWidth;
  }

  @Builder
  defaultSplitter() {
    Image($r('sys.media.ohos_ic_public_arrow_right'))
      .size({ width: this.iconSize / 2, height: this.iconSize })
  }

  getPathHeight() {
    return this.iconSize + 2 * this.breadcrumbPadding;
  }

  @Builder
  defaultCrumb(path: PieBreadcrumbPath, index: number) {
    Button({ type: ButtonType.Normal }) {
      Row() {
        if (path.startIcon) {
          Image(path.startIcon)
            .size({ width: this.iconSize, height: this.iconSize })
        }
        Text(path.path)
          .fontSize(this.breadCrumbSize)
          .fontColor(this.mTextColor)
        if (path.endIcon) {
          Image(path.endIcon)
            .size({ width: this.iconSize, height: this.iconSize })
        }
      }
    }
    .backgroundColor(this.mBackgroundColor)
    .onClick((e) => {
      if (path.onClick) {
        path.onClick.call(this, path.path, e, index);
      }
    })
  }

  build() {
    Row() {
      ForEach(this.breadcrumbPath, (path: PieBreadcrumbPath, index: number) => {
        Row() {
          this.customCrumb(path, index)
          if (index != this.breadcrumbPath.length - 1) {
            this.customSplitter()
          }
        }
      })
    }
  }
}