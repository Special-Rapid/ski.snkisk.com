package com.snkisk.ski

import android.content.res.Configuration
import android.graphics.Rect
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.LayerDrawable
import android.os.Build
import android.view.View
import android.view.Window
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.ScrollView

/** One safe scrolling area, including the keyboard on editable screens. */
internal object ScreenLayout {
    private val pageColor = 0xfff1f7fa.toInt()

    private val buttonColor = 0xff133547.toInt()

    @JvmStatic
    @Suppress("DEPRECATION")
    fun scroll(window: Window, page: View): ScrollView {
        val decor = window.decorView
        // Android 15 can force dark buttons on a light system theme.
        val night = page.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        val darkButtons = Build.VERSION.SDK_INT == 35 && night != Configuration.UI_MODE_NIGHT_YES
        if (Build.VERSION.SDK_INT >= 35) {
            window.isNavigationBarContrastEnforced = false
        } else {
            window.statusBarColor = pageColor
            window.navigationBarColor = buttonColor
        }
        if (Build.VERSION.SDK_INT < 30) {
            decor.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
        }
        return ScrollView(page.context).apply {
            val buttonArea = Rect()
            setBackgroundColor(pageColor)
            setOnApplyWindowInsetsListener { view, insets ->
                if (Build.VERSION.SDK_INT >= 30) {
                    val status = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    val navigation = WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                    val buttons = insets.getInsets(WindowInsets.Type.tappableElement())
                    val hasButtons = buttons.bottom + buttons.left + buttons.right > 0
                    val darkBar = !darkButtons && (hasButtons || Build.VERSION.SDK_INT < 35)
                    val light = if (darkBar) status else status or navigation
                    view.windowInsetsController?.setSystemBarsAppearance(light, status or navigation)
                    if (Build.VERSION.SDK_INT >= 35 && !darkButtons && (buttons.left != buttonArea.left ||
                            buttons.right != buttonArea.right || buttons.bottom != buttonArea.bottom)) {
                        // A navigation mode change can keep the same view bounds.
                        buttonArea.set(buttons.left, 0, buttons.right, buttons.bottom)
                        view.background = LayerDrawable(arrayOf(ColorDrawable(buttonColor), ColorDrawable(pageColor))).apply {
                            setLayerInset(1, buttons.left, 0, buttons.right, buttons.bottom)
                        }
                    }
                    val safe = insets.getInsets(WindowInsets.Type.systemBars() or
                        WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                    view.setPadding(safe.left, safe.top, safe.right, safe.bottom)
                } else {
                    view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                        insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                }
                insets
            }
            addView(page)
        }
    }
}
