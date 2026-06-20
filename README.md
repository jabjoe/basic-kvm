Intro
=====

I got sick of connecting a keyboard and screen to random computers and devices I need to get into. Sure, once it's setup, it can be "headless", but all too often there is no headless way to set it up headless.
My laptop has a screen and keyboard. I don't need more!

For a while I've just been using an HDMI capture stick, so I don't need a screen, but I still needed the keyboard. This is me finally solving my problem with the hardware I have spare, a RP2040 and a USB UART.

<p align="center"><img src="hardware.png" width="750"/></p>


It's only got what I need, so it's basic, but it does the job I need.

<p align="center"><img src="screenshot.png" width="750"/></p>

It's all just Debian packaged Python libs, so if you have to use Pip etc, or just apt, it up to you. Though you will need some non-Python stuff too.

The full list of Debian packages is:

* python3-yaml
* python3-serial
* python3-gi
* gstreamer1.0-gtk3
* gstreamer1.0-plugins-good
* python3-pulsectl (optional, but means audio through video capture too)

You will of course need to build and program on the Pico RP2040 firmware before you can run this.
