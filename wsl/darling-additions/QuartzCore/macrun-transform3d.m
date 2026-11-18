/*
 * macrun: the CATransform3D function family for Cocotron's QuartzCore in
 * Darling (which only exported CATransform3DIdentity). Row-vector convention
 * as documented by Apple: a point p maps to p * M, and Concat(a, b) applies a
 * first, then b.
 */
#import <QuartzCore/CATransform3D.h>
#include <math.h>
#include <stdbool.h>

#import <CoreGraphics/CGAffineTransform.h>

#define MX(t) ((CGFloat*) &(t))

CA_EXPORT bool CATransform3DEqualToTransform(CATransform3D a, CATransform3D b);

CA_EXPORT bool CATransform3DIsIdentity(CATransform3D t)
{
	return CATransform3DEqualToTransform(t, CATransform3DIdentity);
}

CA_EXPORT bool CATransform3DEqualToTransform(CATransform3D a, CATransform3D b)
{
	const CGFloat* x = MX(a);
	const CGFloat* y = MX(b);
	for (int i = 0; i < 16; i++)
		if (x[i] != y[i])
			return false;
	return true;
}

CA_EXPORT CATransform3D CATransform3DMakeTranslation(CGFloat tx, CGFloat ty, CGFloat tz)
{
	CATransform3D t = CATransform3DIdentity;
	t.m41 = tx; t.m42 = ty; t.m43 = tz;
	return t;
}

CA_EXPORT CATransform3D CATransform3DMakeScale(CGFloat sx, CGFloat sy, CGFloat sz)
{
	CATransform3D t = CATransform3DIdentity;
	t.m11 = sx; t.m22 = sy; t.m33 = sz;
	return t;
}

/* Rotation of `angle` radians about the axis (x, y, z); a zero-length axis
   yields the identity. */
CA_EXPORT CATransform3D CATransform3DMakeRotation(CGFloat angle, CGFloat x, CGFloat y, CGFloat z)
{
	CGFloat len = sqrt(x * x + y * y + z * z);
	if (len == 0)
		return CATransform3DIdentity;
	x /= len; y /= len; z /= len;
	CGFloat c = cos(angle), s = sin(angle), k = 1 - c;
	CATransform3D t = CATransform3DIdentity;
	t.m11 = c + k * x * x;     t.m12 = k * x * y + s * z; t.m13 = k * x * z - s * y;
	t.m21 = k * x * y - s * z; t.m22 = c + k * y * y;     t.m23 = k * y * z + s * x;
	t.m31 = k * x * z + s * y; t.m32 = k * y * z - s * x; t.m33 = c + k * z * z;
	return t;
}

CA_EXPORT CATransform3D CATransform3DConcat(CATransform3D a, CATransform3D b)
{
	CATransform3D r;
	const CGFloat* A = MX(a);
	const CGFloat* B = MX(b);
	CGFloat* R = MX(r);
	for (int i = 0; i < 4; i++)
		for (int j = 0; j < 4; j++)
			R[i * 4 + j] = A[i * 4 + 0] * B[0 * 4 + j] + A[i * 4 + 1] * B[1 * 4 + j]
			             + A[i * 4 + 2] * B[2 * 4 + j] + A[i * 4 + 3] * B[3 * 4 + j];
	return r;
}

/* Translate/Scale/Rotate apply the new operation before t. */
CA_EXPORT CATransform3D CATransform3DTranslate(CATransform3D t, CGFloat tx, CGFloat ty, CGFloat tz)
{
	return CATransform3DConcat(CATransform3DMakeTranslation(tx, ty, tz), t);
}

CA_EXPORT CATransform3D CATransform3DScale(CATransform3D t, CGFloat sx, CGFloat sy, CGFloat sz)
{
	return CATransform3DConcat(CATransform3DMakeScale(sx, sy, sz), t);
}

CA_EXPORT CATransform3D CATransform3DRotate(CATransform3D t, CGFloat angle, CGFloat x, CGFloat y, CGFloat z)
{
	return CATransform3DConcat(CATransform3DMakeRotation(angle, x, y, z), t);
}

/* General 4x4 inverse by cofactors; a singular matrix is returned unchanged
   (the documented behaviour). */
CA_EXPORT CATransform3D CATransform3DInvert(CATransform3D t)
{
	const CGFloat* m = MX(t);
	CGFloat inv[16];
	inv[0]  =  m[5]*m[10]*m[15] - m[5]*m[11]*m[14] - m[9]*m[6]*m[15] + m[9]*m[7]*m[14] + m[13]*m[6]*m[11] - m[13]*m[7]*m[10];
	inv[4]  = -m[4]*m[10]*m[15] + m[4]*m[11]*m[14] + m[8]*m[6]*m[15] - m[8]*m[7]*m[14] - m[12]*m[6]*m[11] + m[12]*m[7]*m[10];
	inv[8]  =  m[4]*m[9]*m[15]  - m[4]*m[11]*m[13] - m[8]*m[5]*m[15] + m[8]*m[7]*m[13] + m[12]*m[5]*m[11] - m[12]*m[7]*m[9];
	inv[12] = -m[4]*m[9]*m[14]  + m[4]*m[10]*m[13] + m[8]*m[5]*m[14] - m[8]*m[6]*m[13] - m[12]*m[5]*m[10] + m[12]*m[6]*m[9];
	inv[1]  = -m[1]*m[10]*m[15] + m[1]*m[11]*m[14] + m[9]*m[2]*m[15] - m[9]*m[3]*m[14] - m[13]*m[2]*m[11] + m[13]*m[3]*m[10];
	inv[5]  =  m[0]*m[10]*m[15] - m[0]*m[11]*m[14] - m[8]*m[2]*m[15] + m[8]*m[3]*m[14] + m[12]*m[2]*m[11] - m[12]*m[3]*m[10];
	inv[9]  = -m[0]*m[9]*m[15]  + m[0]*m[11]*m[13] + m[8]*m[1]*m[15] - m[8]*m[3]*m[13] - m[12]*m[1]*m[11] + m[12]*m[3]*m[9];
	inv[13] =  m[0]*m[9]*m[14]  - m[0]*m[10]*m[13] - m[8]*m[1]*m[14] + m[8]*m[2]*m[13] + m[12]*m[1]*m[10] - m[12]*m[2]*m[9];
	inv[2]  =  m[1]*m[6]*m[15]  - m[1]*m[7]*m[14]  - m[5]*m[2]*m[15] + m[5]*m[3]*m[14] + m[13]*m[2]*m[7]  - m[13]*m[3]*m[6];
	inv[6]  = -m[0]*m[6]*m[15]  + m[0]*m[7]*m[14]  + m[4]*m[2]*m[15] - m[4]*m[3]*m[14] - m[12]*m[2]*m[7]  + m[12]*m[3]*m[6];
	inv[10] =  m[0]*m[5]*m[15]  - m[0]*m[7]*m[13]  - m[4]*m[1]*m[15] + m[4]*m[3]*m[13] + m[12]*m[1]*m[7]  - m[12]*m[3]*m[5];
	inv[14] = -m[0]*m[5]*m[14]  + m[0]*m[6]*m[13]  + m[4]*m[1]*m[14] - m[4]*m[2]*m[13] - m[12]*m[1]*m[6]  + m[12]*m[2]*m[5];
	inv[3]  = -m[1]*m[6]*m[11]  + m[1]*m[7]*m[10]  + m[5]*m[2]*m[11] - m[5]*m[3]*m[10] - m[9]*m[2]*m[7]   + m[9]*m[3]*m[6];
	inv[7]  =  m[0]*m[6]*m[11]  - m[0]*m[7]*m[10]  - m[4]*m[2]*m[11] + m[4]*m[3]*m[10] + m[8]*m[2]*m[7]   - m[8]*m[3]*m[6];
	inv[11] = -m[0]*m[5]*m[11]  + m[0]*m[7]*m[9]   + m[4]*m[1]*m[11] - m[4]*m[3]*m[9]  - m[8]*m[1]*m[7]   + m[8]*m[3]*m[5];
	inv[15] =  m[0]*m[5]*m[10]  - m[0]*m[6]*m[9]   - m[4]*m[1]*m[10] + m[4]*m[2]*m[9]  + m[8]*m[1]*m[6]   - m[8]*m[2]*m[5];
	CGFloat det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
	if (det == 0)
		return t;
	CATransform3D r;
	CGFloat* R = MX(r);
	for (int i = 0; i < 16; i++)
		R[i] = inv[i] / det;
	return r;
}

CA_EXPORT CATransform3D CATransform3DMakeAffineTransform(CGAffineTransform m)
{
	CATransform3D t = CATransform3DIdentity;
	t.m11 = m.a;  t.m12 = m.b;
	t.m21 = m.c;  t.m22 = m.d;
	t.m41 = m.tx; t.m42 = m.ty;
	return t;
}

CA_EXPORT bool CATransform3DIsAffine(CATransform3D t)
{
	return t.m13 == 0 && t.m14 == 0 && t.m23 == 0 && t.m24 == 0
	    && t.m31 == 0 && t.m32 == 0 && t.m33 == 1 && t.m34 == 0
	    && t.m43 == 0 && t.m44 == 1;
}

CA_EXPORT CGAffineTransform CATransform3DGetAffineTransform(CATransform3D t)
{
	return CGAffineTransformMake(t.m11, t.m12, t.m21, t.m22, t.m41, t.m42);
}
