#pragma once
#include "pce/runtime.hpp"
#include "pce/video.hpp"
#include <cstddef>

namespace pce {
// The display shader's dedither rule (#109), defined on the CPU so it can be
// tested exactly. runtime/shaders/display.hlsl implements the same rule per
// texel; the two must stay in step.
//
// PC Engine art relied on composite blur to blend one-pixel dithering. A pixel
// is the middle of an alternation when its left and right neighbours are the
// same colour and it is not. It is blended only when a horizontal neighbour is
// the middle of an alternation too, so a checkerboard or stripe run blends but
// a lone one-pixel line or dot, such as an outline, is left alone. A blended
// pixel moves halfway to its neighbours' colour at strength 100. Comparison is
// exact. Positions outside the frame take the nearest edge pixel, as the
// shader's clamped loads do, so an edge pixel is never blended.
//
// Presentation only: guest state, captures and checkpoints are unaffected.
inline VideoFrame dedither(const VideoFrame& frame,unsigned strength) {
    if(strength>100)throw Fault("dedither strength out of range");
    if(frame.rgb.size()!=std::size_t(frame.width)*frame.height*3)throw Fault("invalid dedither frame");
    VideoFrame out=frame;
    if(!strength || frame.width<3)return out;
    const auto last=static_cast<int>(frame.width)-1;
    for(unsigned y=0;y<frame.height;++y) {
        const auto* row=frame.rgb.data()+std::size_t(y)*frame.width*3;
        auto at=[&](int x){return row+3*static_cast<std::size_t>(x<0 ? 0:x>last ? last:x);};
        auto same=[](const std::uint8_t* a,const std::uint8_t* b){return a[0]==b[0] && a[1]==b[1] && a[2]==b[2];};
        auto middle=[&](int x){return same(at(x-1),at(x+1)) && !same(at(x),at(x-1));};
        for(int x=0;x<=last;++x) {
            if(!middle(x) || !(middle(x-1) || middle(x+1)))continue;
            const auto* centre=at(x);const auto* side=at(x-1);
            auto* target=out.rgb.data()+(std::size_t(y)*frame.width+static_cast<unsigned>(x))*3;
            // centre + (side - centre) * strength/200, nearest with ties up.
            for(unsigned c=0;c<3;++c)
                target[c]=static_cast<std::uint8_t>((centre[c]*(200-strength)+side[c]*strength+100)/200);
        }
    }
    return out;
}
} // namespace pce
